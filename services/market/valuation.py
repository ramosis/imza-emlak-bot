from __future__ import annotations

import time
from datetime import datetime
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from services.normalizer import (
    PROPERTY_CATEGORY_GROUPS,
    normalize_listing_type,
    normalize_neighborhood,
    normalize_property_type,
    rooms_match,
    tr_norm,
)
from services.market.sqm_and_rows import (
    AGE_BUCKET_LABELS,
    KUTAHYA_NEIGHBORHOOD_CENTERS,
    RESIDENTIAL_NET_TO_GROSS,
    _LAND_TYPES,
    _area_band_ok,
    _collect_market_rows,
    _fast_age_days,
    _haversine_m,
    _matches_age_filter,
    _nearest_kutahya_neighborhood,
    _percentile,
)



_ISOCHRONE_CACHE: Dict[tuple, tuple[float, Optional[Dict[str, Any]]]] = {}
_ISOCHRONE_TTL_S = 86400.0


def _fetch_walking_isochrone(lat: float, lng: float, dist_m: int) -> Optional[Dict[str, Any]]:
    """OpenStreetMap / Valhalla sokak ağı üzerinden gerçek yürüyüş mesafesi (isochrone) GeoJSON poligonu çeker (kesin 2.2sn duvar saati sınırı)."""
    key = (round(float(lat), 4), round(float(lng), 4), int(dist_m))
    now_t = time.monotonic()
    cached = _ISOCHRONE_CACHE.get(key)
    if cached and (now_t - cached[0]) < _ISOCHRONE_TTL_S:
        return cached[1]
    if len(_ISOCHRONE_CACHE) > 256:
        _ISOCHRONE_CACHE.clear()

    import concurrent.futures
    import json as _json
    import urllib.request

    payload = {
        "locations": [{"lat": float(lat), "lon": float(lng)}],
        "costing": "pedestrian",
        "contours": [{"distance": round(max(0.05, min(10.0, float(dist_m) / 1000.0)), 3)}],
        "polygons": True,
        "denoise": 0.2,
    }

    def _do_req() -> Optional[Dict[str, Any]]:
        req = urllib.request.Request(
            "https://valhalla1.openstreetmap.de/isochrone",
            data=_json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "ImzaGYO-ValuationMap/1.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            if resp.status == 200:
                body = _json.loads(resp.read().decode("utf-8"))
                feats = body.get("features") or []
                if feats and isinstance(feats[0], dict):
                    g = feats[0].get("geometry")
                    if isinstance(g, dict) and g.get("type") in ("Polygon", "MultiPolygon"):
                        return g
        return None

    geom: Optional[Dict[str, Any]] = None
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    fut = ex.submit(_do_req)
    try:
        geom = fut.result(timeout=2.2)
    except Exception:
        geom = None
    finally:
        ex.shutdown(wait=False)

    if geom is not None:
        _ISOCHRONE_CACHE[key] = (now_t, geom)
    return geom


def _point_in_ring(lng: float, lat: float, ring: List[List[float]]) -> bool:
    n = len(ring)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = float(ring[i][0]), float(ring[i][1])
        xj, yj = float(ring[j][0]), float(ring[j][1])
        if ((yi > lat) != (yj > lat)) and (lng < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _point_in_geojson(lng: float, lat: float, geom: Optional[Dict[str, Any]]) -> bool:
    if not geom:
        return False
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    if gtype == "Polygon" and coords:
        if not _point_in_ring(lng, lat, coords[0]):
            return False
        for hole in coords[1:]:
            if _point_in_ring(lng, lat, hole):
                return False
        return True
    if gtype == "MultiPolygon":
        for poly in coords:
            if poly and _point_in_ring(lng, lat, poly[0]):
                if not any(_point_in_ring(lng, lat, hole) for hole in poly[1:]):
                    return True
    return False


def _apply_inflation_to_row(item: Dict[str, Any], monthly_pct: float, today_date: Any) -> bool:
    """15 günden eski ilan fiyatını aylık enflasyon oranıyla bugünkü TL değerine taşır."""
    item["raw_price"] = int(item.get("price") or 0)
    item["raw_pps"] = int(item.get("pps") or 0)
    item["inflation_adj_pct"] = 0
    item["age_days"] = 0
    pdate = str(item.get("price_date") or "").strip()[:10]
    age_days = _fast_age_days(pdate, today_date)
    item["age_days"] = age_days
    if monthly_pct <= 0.0 or age_days < 15:
        return False
    months = age_days / 30.4375
    factor = (1.0 + (monthly_pct / 100.0)) ** months
    item["price"] = int(round(item["raw_price"] * factor))
    item["pps"] = int(round(item["raw_pps"] * factor))
    item["inflation_adj_pct"] = int(round((factor - 1.0) * 100.0))
    return item["inflation_adj_pct"] > 0


def _rent_medians(rent_pool: List[Dict[str, Any]]) -> Tuple[Dict[str, int], int]:
    by_nb: Dict[str, List[int]] = {}
    city_vals: List[int] = []
    for rr in rent_pool:
        if rr["pps"] <= 0:
            continue
        city_vals.append(rr["pps"])
        if rr.get("neighborhood"):
            by_nb.setdefault(rr["neighborhood"], []).append(rr["pps"])
    nb_med = {k: int(round(median(v))) for k, v in by_nb.items() if len(v) >= 2}
    city_med = int(round(median(city_vals))) if city_vals else 0
    return nb_med, city_med


def _amort_years_for(pps: float, nb: str, rent_nb: Dict[str, int], rent_city: int, lt_f: str) -> float:
    if lt_f != "satilik" or pps <= 0:
        return 0.0
    rm = rent_nb.get(nb) or rent_city
    if not rm:
        return 0.0
    return min(99.0, round(float(pps) / (rm * 12.0), 1))


def _build_nb_cells(
    pool: List[Dict[str, Any]],
    rent_nb: Dict[str, int],
    rent_city: int,
    lt_f: str,
    pc_for: Any,
) -> List[Dict[str, Any]]:
    """Mahalle düzeyinde harita katman metrikleri (GPS'li ilan az iken bile 5'li ısı haritasını besler)."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for x in pool:
        nb = x.get("neighborhood")
        if nb:
            groups.setdefault(nb, []).append(x)
    all_pps = [x["pps"] for x in pool if x["pps"] > 0]
    pool_med = int(round(median(all_pps))) if all_pps else 0
    cells: List[Dict[str, Any]] = []
    for nb, grp in groups.items():
        center = KUTAHYA_NEIGHBORHOOD_CENTERS.get(nb)
        vals = [g["pps"] for g in grp if g["pps"] > 0]
        if not center or not vals:
            continue
        med = int(round(median(vals)))
        drops: List[int] = []
        for g in grp:
            pc = pc_for(g)
            if pc and int(pc.get("delta_pct") or 0) < 0:
                drops.append(int(pc["delta_pct"]))
        deal_count = sum(1 for g in grp if pool_med > 0 and g["pps"] <= pool_med * 0.88)
        cells.append(
            {
                "neighborhood": nb,
                "lat": center[0],
                "lng": center[1],
                "count": len(grp),
                "median_m2": med,
                "vs_city_pct": int(round(((med - pool_med) / float(pool_med)) * 100.0)) if pool_med > 0 else 0,
                "amort_years": _amort_years_for(med, nb, rent_nb, rent_city, lt_f),
                "fsbo_count": sum(1 for g in grp if g["source"] == "fsbo"),
                "deal_count": deal_count,
                "drop_count": len(drops),
                "avg_drop_pct": int(round(sum(drops) / len(drops))) if drops else 0,
            }
        )
    cells.sort(key=lambda c: -c["count"])
    return cells


def valuate_property(
    db_obj: Any,
    lat: float = 0.0,
    lng: float = 0.0,
    radius_m: int = 500,
    neighborhood: str = "",
    listing_type: str = "satilik",
    property_category: str = "",
    property_type: str = "Daire",
    sqm: int = 100,
    rooms: str = "",
    age_bucket: str = "",
    in_site: str = "",
    days: int = 90,
    source_filter: str = "all",
    sqm_mode: str = "auto",
    strict_radius: bool = False,
    distance_mode: str = "straight",
    inflation_monthly_pct: float = 0.0,
    inflation_mode: str = "fixed",
    area_band: str = "",
    land_zoning: str = "",
    land_deed: str = "",
    isochrone_override: Optional[Dict[str, Any]] = None,
    walk_graph_override: Any = None,
) -> Dict[str, Any]:
    """
    Hızlı Değerleme & Emsal Motoru:
    Haritada seçilen nokta (veya mahalle) çevresindeki benzer emsalleri bulup
    Hızlı Satış / Adil Piyasa / Liste bandı, kira/amortisman, yerel sokak/Valhalla yürüyüş poligonu ve enflasyon düzeltmesi üretir.
    """
    eff_sqm = max(15, int(sqm or 100))
    eff_radius = max(50, min(10_000, int(radius_m or 500)))
    eff_infl_mode = str(inflation_mode or "fixed").strip().lower()
    if eff_infl_mode not in ("off", "auto", "fixed"):
        eff_infl_mode = "fixed"
    eff_infl = 0.0 if eff_infl_mode == "off" else max(0.0, min(15.0, float(inflation_monthly_pct or 0.0)))
    dm_raw = str(distance_mode or "").strip().lower()
    if dm_raw == "local_walking":
        req_dist_mode = "local_walking"
    elif dm_raw == "walking":
        req_dist_mode = "walking"
    else:
        req_dist_mode = "straight"
    lt_f = normalize_listing_type(listing_type) or "satilik"
    cat_f = tr_norm(property_category).replace(" ", "_") if property_category else ""
    cat_allowed = PROPERTY_CATEGORY_GROUPS.get(cat_f) if cat_f and cat_f not in ("all", "tumu") else None
    pt_f = normalize_property_type(property_type) if property_type and tr_norm(property_type) not in ("tumu", "all") else ""
    nb_f = normalize_neighborhood(neighborhood) if neighborhood else ""
    has_coord = 35.0 <= float(lat or 0) <= 43.0 and 25.0 <= float(lng or 0) <= 46.0
    eff_sqm_mode = str(sqm_mode or "auto").strip().lower()
    if eff_sqm_mode not in ("net", "gross", "auto"):
        eff_sqm_mode = "auto"

    all_rows = _collect_market_rows(
        db_obj, sqm_mode=eff_sqm_mode, days=days, source_filter=source_filter, need_hooks=False
    )
    if not all_rows and days > 0:
        all_rows = _collect_market_rows(
            db_obj, sqm_mode=eff_sqm_mode, days=0, source_filter=source_filter, need_hooks=False
        )

    today_date = datetime.now().date()
    monthly_med_map: Dict[str, int] = {}
    latest_month_med = 0
    if eff_infl_mode == "auto":
        m_buckets: Dict[str, List[int]] = {}
        for r in all_rows:
            if r["listing_type"] != lt_f or (pt_f and r["property_type"] != pt_f):
                continue
            ym = str(r.get("price_date") or "")[:7]
            if len(ym) == 7:
                m_buckets.setdefault(ym, []).append(r["pps"])
        for ym, vals in sorted(m_buckets.items()):
            if len(vals) >= 5:
                monthly_med_map[ym] = int(round(median(vals)))
        if len(monthly_med_map) >= 2:
            latest_month_med = monthly_med_map[sorted(monthly_med_map.keys())[-1]]

    def _adjust_row_auto(item: Dict[str, Any]) -> None:
        item["raw_price"] = int(item.get("price") or 0)
        item["raw_pps"] = int(item.get("pps") or 0)
        item["inflation_adj_pct"] = 0
        item["age_days"] = 0
        pdate = str(item.get("price_date") or "").strip()[:10]
        item["age_days"] = _fast_age_days(pdate, today_date)
        if latest_month_med > 0 and item["age_days"] >= 15:
            ym = pdate[:7]
            base_m = monthly_med_map.get(ym, 0)
            if base_m > 0 and latest_month_med != base_m:
                factor = max(0.75, min(2.5, latest_month_med / float(base_m)))
                item["price"] = int(round(item["raw_price"] * factor))
                item["pps"] = int(round(item["raw_pps"] * factor))
                item["inflation_adj_pct"] = int(round((factor - 1.0) * 100.0))

    # Aynı işlem + mülk tipi havuzu
    pool: List[Dict[str, Any]] = []
    rent_pool: List[Dict[str, Any]] = []
    for r in all_rows:
        if cat_allowed is not None and r["property_type"] not in cat_allowed:
            continue
        if pt_f and r["property_type"] != pt_f:
            continue
        if r["listing_type"] == "kiralik":
            rr = dict(r)
            if eff_infl_mode == "auto":
                _adjust_row_auto(rr)
            else:
                _apply_inflation_to_row(rr, eff_infl, today_date)
            rent_pool.append(rr)
        if r["listing_type"] != lt_f:
            continue
        if not _area_band_ok(r["sqm"], area_band):
            continue
        if land_zoning:
            rz = r.get("land_zoning") or ""
            if land_zoning == "imarli":
                if rz not in ("imarli", "ticari", "sanayi"):
                    continue
            elif rz != land_zoning:
                continue
        if land_deed and (r.get("land_deed") or "") != land_deed:
            continue
        item = dict(r)
        if eff_infl_mode == "auto":
            _adjust_row_auto(item)
        else:
            _apply_inflation_to_row(item, eff_infl, today_date)
        if has_coord and 35.0 <= r["lat"] <= 43.0 and 25.0 <= r["lng"] <= 46.0:
            item["distance_m"] = _haversine_m(float(lat), float(lng), r["lat"], r["lng"])
        else:
            item["distance_m"] = None
        item["distance_is_walk"] = False
        pool.append(item)

    is_land = cat_f == "arsa" or pt_f in _LAND_TYPES
    rent_nb_med, rent_city_med = _rent_medians(rent_pool)

    # Fiyat geçmişi değişimlerini toplu çek (FSBO + Ofis + İnşaat + Banka -> 'fsbo', Portföy -> 'property')
    fsbo_pc = db_obj.get_price_change_map(
        "fsbo", [x["id"] for x in pool if x["source"] != "portfolio"]
    )
    prop_pc = db_obj.get_price_change_map(
        "property", [x["id"] for x in pool if x["source"] == "portfolio"]
    )

    def _pc_for(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if item["source"] == "portfolio":
            return prop_pc.get(item["id"])
        return fsbo_pc.get(item["id"])

    nb_cells = _build_nb_cells(pool, rent_nb_med, rent_city_med, lt_f, _pc_for)

    # Kademeli kapsam seçimi (Yürüyüş Poligonu / Yarıçap -> Tıklanan Mahalle -> Geniş Yarıçap -> Kütahya Geneli)
    selected: List[Dict[str, Any]] = []
    scope = "city"
    scope_label = "Kütahya Geneli"
    scope_note = ""
    inferred_nb = nb_f
    in_rad_count = 0
    isochrone_geom: Optional[Dict[str, Any]] = None
    walk_segments: List[List[Any]] = []
    wg_used: Any = walk_graph_override
    eff_dist_mode = "straight"

    if has_coord:
        with_dist = [x for x in pool if x["distance_m"] is not None]
        with_dist.sort(key=lambda x: x["distance_m"])
        if req_dist_mode == "local_walking":
            from services.walk_network import get_kutahya_walk_graph

            wg = walk_graph_override if walk_graph_override is not None else get_kutahya_walk_graph()
            wg_used = wg
            if wg is not None:
                t_pairs = [(i, x["lat"], x["lng"]) for i, x in enumerate(with_dist)]
                wres = wg.compute_walk_zone(
                    float(lat),
                    float(lng),
                    eff_radius,
                    targets=t_pairs,
                    measure_dist_m=max(eff_radius, 2000),
                )
                if wres.get("in_coverage") and wres.get("isochrone"):
                    eff_dist_mode = "local_walking"
                    isochrone_geom = wres["isochrone"]
                    walk_segments = wres.get("segments") or []
                    wd_map = wres.get("distances") or {}
                    all_wd_map = wres.get("all_distances") or wd_map
                    in_rad = []
                    for i, x in enumerate(with_dist):
                        if i in all_wd_map:
                            x["distance_m"] = all_wd_map[i]
                            x["distance_is_walk"] = True
                        if i in wd_map:
                            x["distance_m"] = wd_map[i]
                            x["distance_is_walk"] = True
                            in_rad.append(x)
                    o_snap_m = float(wres.get("origin_snap_m") or 0.0)
                    if o_snap_m > 100.0:
                        scope_note = f"Seçilen nokta en yakın açık sokağa {int(round(o_snap_m))} m içeride (kapalı site yolları hariç)."
                else:
                    in_rad = []
                    scope_note = "Seçilen nokta yerel Kütahya sokak ağı dışında; '🌐 Online Yürüyüş Ağı' veya '⭕ Kuş Uçuşu' seçebilirsiniz."
            else:
                in_rad = []
                scope_note = "Yerel sokak ağı dosyası yüklenemedi."
        elif req_dist_mode == "walking":
            isochrone_geom = isochrone_override if isochrone_override is not None else _fetch_walking_isochrone(float(lat), float(lng), eff_radius)
            if isochrone_geom:
                eff_dist_mode = "walking"
                in_rad = [x for x in with_dist if _point_in_geojson(x["lng"], x["lat"], isochrone_geom)]
            else:
                in_rad = [x for x in with_dist if x["distance_m"] <= eff_radius]
                scope_note = "⚠️ Online Yürüyüş Ağı şu an yanıt vermedi; anlık sonuç için '🚶 Yerel Sokak Ağı' seçebilirsiniz."
        else:
            in_rad = [x for x in with_dist if x["distance_m"] <= eff_radius]
        in_rad_count = len(in_rad)
        mode_word = "yerel sokak yürüyüşü" if eff_dist_mode == "local_walking" else ("yürüyüş yolu" if eff_dist_mode == "walking" else "yarıçap")
        if strict_radius:
            selected = in_rad
            scope = "radius"
            scope_label = f"Kesin {eff_radius} m {mode_word}"
            if not selected and not scope_note:
                scope_note = f"{eff_radius} m {mode_word} içinde koordinatlı ilan henüz yok (veritabanında toplam {len(with_dist)} koordinatlı ilan var)."
        elif len(in_rad) >= 3:
            selected = in_rad
            scope = "radius"
            scope_label = f"{eff_radius} m {mode_word}"
        else:
            # Tıklanan noktadan mahalleyi tahmin et (önce en yakın GPS'li ilandan, yoksa Kütahya mahalle merkezlerinden)
            if not inferred_nb:
                if with_dist and with_dist[0]["distance_m"] <= eff_radius and with_dist[0].get("neighborhood"):
                    inferred_nb = with_dist[0]["neighborhood"]
                else:
                    inferred_nb = _nearest_kutahya_neighborhood(float(lat), float(lng))

            # Önce tıklanan mahallede yeterli emsal varsa ona odaklan (Kütahya geneline düşmek yerine!)
            if inferred_nb:
                in_nb = [x for x in pool if x.get("neighborhood") == inferred_nb]
                if len(in_nb) >= 2:
                    selected = in_nb
                    scope = "neighborhood"
                    scope_label = f"{inferred_nb} Mahallesi"
                    extra_nb = f"{eff_radius} m {mode_word} alanında {in_rad_count} GPS'li ilan olduğu için otomatik {inferred_nb} Mahallesi emsallerine geçildi."
                    scope_note = f"{scope_note} • {extra_nb}" if scope_note else extra_nb

            if not selected:
                exp_r = max(eff_radius * 2, 1500)
                in_exp = [x for x in with_dist if x["distance_m"] <= exp_r]
                if len(in_exp) >= 3:
                    selected = in_exp
                    scope = "expanded_radius"
                    scope_label = f"{exp_r} m genişletilmiş yarıçap"
                    extra_exp = f"{eff_radius} m çapta {in_rad_count} ilan olduğu için {exp_r} m'ye genişletildi."
                    scope_note = f"{scope_note} • {extra_exp}" if scope_note else extra_exp

    if not selected and not strict_radius and inferred_nb:
        in_nb = [x for x in pool if x.get("neighborhood") == inferred_nb]
        if len(in_nb) >= 2:
            selected = in_nb
            scope = "neighborhood"
            scope_label = f"{inferred_nb} Mahallesi"

    if not selected and not strict_radius:
        selected = list(pool)
        scope = "city"
        scope_label = "Kütahya Geneli"
        if has_coord:
            extra_city = f"Seçilen bölgede yeterli emsal bulunamadı ({in_rad_count} GPS'li); Kütahya geneli kullanıldı."
            scope_note = f"{scope_note} • {extra_city}" if scope_note else extra_city

    # Oda filtresi varsa, yeterli örnek kalıyorsa daralt
    if rooms:
        room_sub = [x for x in selected if rooms_match(x.get("rooms") or "", rooms)]
        if len(room_sub) >= 3:
            selected = room_sub
            scope_label = f"{scope_label} • {rooms}"

    if is_land and (land_zoning or land_deed):
        scope_note = (scope_note + " ").lstrip() + "İmar/tapu bilgisi belirtmeyen ilanlar bu filtrede dışında kalır."

    nearby_pois: List[Dict[str, Any]] = []
    if has_coord:
        from services.poi_service import find_nearby_pois

        nearby_pois = find_nearby_pois(
            float(lat),
            float(lng),
            walk_graph=wg_used,
            max_walk_m=2000,
        )

    pps_vals = sorted(x["pps"] for x in selected if x["pps"] > 0)
    if not pps_vals:
        pool_pps = [x["pps"] for x in pool if x["pps"] > 0]
        pool_med = int(round(median(pool_pps))) if pool_pps else 0
        fallback_pts = []
        for x in pool:
            if 35.0 <= x["lat"] <= 43.0 and 25.0 <= x["lng"] <= 46.0:
                d_pct = int(round(((x["pps"] - pool_med) / float(pool_med)) * 100.0)) if pool_med > 0 else 0
                band = "deal" if d_pct <= -12 else ("high" if d_pct >= 15 else "fair")
                pc = _pc_for(x)
                fallback_pts.append(
                    {
                        "id": x["id"],
                        "source": x["source"],
                        "title": x["title"][:80],
                        "neighborhood": x["neighborhood"],
                        "price": x["price"],
                        "sqm": x["sqm"],
                        "sqm_kind": x.get("sqm_kind") or "",
                        "net_sqm": int(x.get("net_sqm") or 0),
                        "gross_sqm": int(x.get("gross_sqm") or 0),
                        "price_per_sqm": x["pps"],
                        "price_date": x.get("price_date") or "",
                        "price_change": pc,
                        "age_bucket": x["age_bucket"],
                        "in_site": x["in_site"],
                        "lat": x["lat"],
                        "lng": x["lng"],
                        "distance_m": x["distance_m"],
                        "in_scope": False,
                        "band": band,
                        "delta_pct": d_pct,
                        "amort_years": _amort_years_for(x["pps"], x.get("neighborhood") or "", rent_nb_med, rent_city_med, lt_f),
                        "drop_pct": int(pc.get("delta_pct") or 0) if pc and int(pc.get("delta_pct") or 0) < 0 else 0,
                        "land_zoning": x.get("land_zoning") or "",
                        "land_deed": x.get("land_deed") or "",
                        "url": x.get("url") or "",
                    }
                )
                if len(fallback_pts) >= 400:
                    break
        return {
            "ok": True,
            "has_estimate": False,
            "is_land": is_land,
            "nb_cells": nb_cells,
            "scope": scope,
            "scope_label": scope_label,
            "scope_note": scope_note,
            "sqm_mode": "land" if is_land else eff_sqm_mode,
            "sqm_summary": {"exact_count": 0, "est_count": 0, "fallback_count": 0, "net_gross_ratio": RESIDENTIAL_NET_TO_GROSS},
            "inferred_neighborhood": inferred_nb,
            "distance_mode": eff_dist_mode,
            "isochrone_geojson": isochrone_geom,
            "walk_segments": walk_segments,
            "walk_radius_m": eff_radius if eff_dist_mode == "local_walking" else 0,
            "nearby_pois": nearby_pois,
            "inflation_monthly_pct": eff_infl,
            "inflation_adjusted_count": 0,
            "sample_count": 0,
            "confidence": "none",
            "estimate": {},
            "adjustments": [],
            "comparables": [],
            "all_map_points": fallback_pts,
            "neighborhoods": sorted({x["neighborhood"] for x in pool if x.get("neighborhood")}),
        }

    base_p25 = _percentile(pps_vals, 0.25)
    base_med = _percentile(pps_vals, 0.50)
    base_p75 = _percentile(pps_vals, 0.75)

    # Şeffaf bina yaşı ve site içi düzeltme çarpanları (yalnızca konut/işyerinde, seçili kümede temsil azsa uygula)
    adjustments: List[Dict[str, Any]] = []
    mult = 1.0
    city_med = int(round(median(x["pps"] for x in pool))) if pool else base_med

    if not is_land and age_bucket in AGE_BUCKET_LABELS:
        sel_age_ratio = sum(1 for x in selected if _matches_age_filter(x, age_bucket)) / max(1, len(selected))
        age_pool = [x["pps"] for x in pool if _matches_age_filter(x, age_bucket)]
        if sel_age_ratio < 0.6 and len(age_pool) >= 3 and city_med > 0:
            age_med = int(round(median(age_pool)))
            raw_pct = round(((age_med - city_med) / float(city_med)) * 100.0)
            capped = max(-20, min(25, int(raw_pct)))
            if abs(capped) >= 2:
                mult *= 1.0 + (capped / 100.0)
                adjustments.append({"label": f"Bina Yaşı ({AGE_BUCKET_LABELS[age_bucket]})", "pct": capped})

    if not is_land and in_site in ("1", "0"):
        want_site = in_site == "1"
        sel_site_ratio = sum(1 for x in selected if bool(x.get("in_site")) == want_site) / max(1, len(selected))
        site_vals = [x["pps"] for x in pool if x.get("in_site")]
        std_vals = [x["pps"] for x in pool if not x.get("in_site")]
        if sel_site_ratio < 0.6 and len(site_vals) >= 3 and len(std_vals) >= 3:
            s_med = median(site_vals)
            st_med = median(std_vals)
            if st_med > 0:
                prem = round(((s_med - st_med) / float(st_med)) * 100.0)
                delta = prem if want_site else -round(prem * 0.5)
                capped = max(-15, min(20, int(delta)))
                if abs(capped) >= 2:
                    mult *= 1.0 + (capped / 100.0)
                    adjustments.append(
                        {"label": "Site İçi Primi" if want_site else "Standart Bina Ayarı", "pct": capped}
                    )

    adj_p25 = int(round(base_p25 * mult))
    adj_med = int(round(base_med * mult))
    adj_p75 = int(round(base_p75 * mult))

    # Tahmini aylık kira & amortisman (yalnızca satılık için)
    est_rent = 0
    amort_years = 0.0
    if lt_f == "satilik" and rent_pool:
        r_candidates: List[int] = []
        if has_coord:
            for rr in rent_pool:
                if 35.0 <= rr["lat"] <= 43.0 and 25.0 <= rr["lng"] <= 46.0:
                    if _haversine_m(float(lat), float(lng), rr["lat"], rr["lng"]) <= max(eff_radius * 2, 1500):
                        r_candidates.append(rr["pps"])
        if len(r_candidates) < 2 and inferred_nb:
            r_candidates = [rr["pps"] for rr in rent_pool if rr.get("neighborhood") == inferred_nb]
        if not r_candidates:
            r_candidates = [rr["pps"] for rr in rent_pool]
        if r_candidates:
            rent_m2 = int(round(median(r_candidates)))
            est_rent = int(round(rent_m2 * eff_sqm / 500.0) * 500)
            if est_rent > 0 and adj_med > 0:
                amort_years = round((adj_med * eff_sqm) / (est_rent * 12.0), 1)

    # Güven derecesi
    n_cnt = len(selected)
    if scope in ("radius", "neighborhood") and n_cnt >= 8:
        confidence = "high"
    elif n_cnt >= 4:
        confidence = "medium"
    else:
        confidence = "low"

    # Emsal sıralaması (yakınlık + m² benzerliği)
    selected.sort(
        key=lambda x: (
            x["distance_m"] if x["distance_m"] is not None else 999_999,
            abs(x["sqm"] - eff_sqm),
        )
    )
    selected_ids = {(x["source"], x["id"]) for x in selected}

    drop_pcts = [
        int(pc["delta_pct"])
        for x in selected
        for pc in (_pc_for(x),)
        if pc and int(pc.get("delta_pct") or 0) < 0
    ]
    avg_drop_pct = int(round(sum(drop_pcts) / len(drop_pcts))) if drop_pcts else 0

    infl_adj_count = sum(1 for x in selected if int(x.get("inflation_adj_pct") or 0) > 0)
    exact_kind = "net" if eff_sqm_mode == "net" else ("gross" if eff_sqm_mode == "gross" else "")
    est_kind = "est_net" if eff_sqm_mode == "net" else ("est_gross" if eff_sqm_mode == "gross" else "")
    sqm_exact_cnt = sum(1 for x in selected if (x.get("sqm_kind") or "") in (exact_kind, "land")) if exact_kind else len(selected)
    sqm_est_cnt = sum(1 for x in selected if (x.get("sqm_kind") or "") == est_kind) if est_kind else 0
    sqm_fallback_cnt = max(0, len(selected) - sqm_exact_cnt - sqm_est_cnt) if (not is_land and exact_kind) else 0

    comparables = [
        {
            "id": x["id"],
            "source": x["source"],
            "title": x["title"][:90],
            "neighborhood": x["neighborhood"],
            "property_type": x["property_type"],
            "rooms": x["rooms"],
            "price": x["price"],
            "raw_price": x.get("raw_price", x["price"]),
            "inflation_adj_pct": int(x.get("inflation_adj_pct") or 0),
            "age_days": int(x.get("age_days") or 0),
            "sqm": x["sqm"],
            "sqm_kind": x.get("sqm_kind") or "",
            "net_sqm": int(x.get("net_sqm") or 0),
            "gross_sqm": int(x.get("gross_sqm") or 0),
            "price_per_sqm": x["pps"],
            "price_date": x.get("price_date") or "",
            "price_change": _pc_for(x),
            "age_bucket": x["age_bucket"],
            "in_site": x["in_site"],
            "builder_name": x["builder_name"],
            "land_zoning": x.get("land_zoning") or "",
            "land_deed": x.get("land_deed") or "",
            "zoning_status": x.get("zoning_status") or "",
            "kaks_emsal": x.get("kaks_emsal") or "",
            "gabari": x.get("gabari") or "",
            "deed_status": x.get("deed_status") or "",
            "ada_no": x.get("ada_no") or "",
            "parsel_no": x.get("parsel_no") or "",
            "lat": x["lat"],
            "lng": x["lng"],
            "distance_m": x["distance_m"],
            "distance_is_walk": bool(x.get("distance_is_walk")),
            "url": x.get("url") or "",
            "delta_pct": int(round(((x["pps"] - adj_med) / float(adj_med)) * 100.0)) if adj_med > 0 else 0,
        }
        for x in selected[:30]
    ]

    all_map_points = []
    for x in pool:
        if 35.0 <= x["lat"] <= 43.0 and 25.0 <= x["lng"] <= 46.0:
            d_pct = int(round(((x["pps"] - adj_med) / float(adj_med)) * 100.0)) if adj_med > 0 else 0
            band = "deal" if d_pct <= -12 else ("high" if d_pct >= 15 else "fair")
            all_map_points.append(
                {
                    "id": x["id"],
                    "source": x["source"],
                    "title": x["title"][:80],
                    "neighborhood": x["neighborhood"],
                    "price": x["price"],
                    "sqm": x["sqm"],
                    "sqm_kind": x.get("sqm_kind") or "",
                    "net_sqm": int(x.get("net_sqm") or 0),
                    "gross_sqm": int(x.get("gross_sqm") or 0),
                    "price_per_sqm": x["pps"],
                    "price_date": x.get("price_date") or "",
                    "price_change": _pc_for(x),
                    "age_bucket": x["age_bucket"],
                    "in_site": x["in_site"],
                    "lat": x["lat"],
                    "lng": x["lng"],
                    "distance_m": x["distance_m"],
                    "in_scope": (x["source"], x["id"]) in selected_ids,
                    "band": band,
                    "delta_pct": d_pct,
                    "amort_years": _amort_years_for(x["pps"], x.get("neighborhood") or "", rent_nb_med, rent_city_med, lt_f),
                    "drop_pct": int((_pc_for(x) or {}).get("delta_pct") or 0) if int(((_pc_for(x) or {}).get("delta_pct")) or 0) < 0 else 0,
                    "land_zoning": x.get("land_zoning") or "",
                    "land_deed": x.get("land_deed") or "",
                    "zoning_status": x.get("zoning_status") or "",
                    "kaks_emsal": x.get("kaks_emsal") or "",
                    "gabari": x.get("gabari") or "",
                    "deed_status": x.get("deed_status") or "",
                    "ada_no": x.get("ada_no") or "",
                    "parsel_no": x.get("parsel_no") or "",
                    "url": x.get("url") or "",
                }
            )
            if len(all_map_points) >= 400:
                break

    def _round_price(v: float) -> int:
        if lt_f == "kiralik":
            return int(round(v / 500.0) * 500)
        if v < 1_000_000:
            return int(round(v / 1_000.0) * 1_000)
        return int(round(v / 10_000.0) * 10_000)

    return {
        "ok": True,
        "has_estimate": True,
        "scope": scope,
        "scope_label": scope_label,
        "scope_note": scope_note,
        "sqm_mode": "land" if is_land else eff_sqm_mode,
        "sqm_summary": {
            "exact_count": sqm_exact_cnt,
            "est_count": sqm_est_cnt,
            "fallback_count": sqm_fallback_cnt,
            "net_gross_ratio": RESIDENTIAL_NET_TO_GROSS,
        },
        "inferred_neighborhood": inferred_nb,
        "distance_mode": eff_dist_mode,
        "isochrone_geojson": isochrone_geom,
        "walk_segments": walk_segments,
        "walk_radius_m": eff_radius if eff_dist_mode == "local_walking" else 0,
        "nearby_pois": nearby_pois,
        "inflation_monthly_pct": eff_infl,
        "inflation_adjusted_count": infl_adj_count,
        "is_land": is_land,
        "nb_cells": nb_cells,
        "sample_count": n_cnt,
        "source_counts": {
            "fsbo": sum(1 for x in selected if x["source"] == "fsbo"),
            "agency": sum(1 for x in selected if x["source"] == "agency"),
            "builder": sum(1 for x in selected if x["source"] == "builder"),
            "bank": sum(1 for x in selected if x["source"] == "bank"),
            "portfolio": sum(1 for x in selected if x["source"] == "portfolio"),
        },
        "confidence": confidence,
        "estimate": {
            "sqm": eff_sqm,
            "m2_low": adj_p25,
            "m2_median": adj_med,
            "m2_high": adj_p75,
            "donum_low": adj_p25 * 1000,
            "donum_median": adj_med * 1000,
            "donum_high": adj_p75 * 1000,
            "quick_sale_price": _round_price(adj_p25 * eff_sqm),
            "fair_price": _round_price(adj_med * eff_sqm),
            "list_price": _round_price(adj_p75 * eff_sqm),
            "est_rent": est_rent,
            "amort_years": amort_years,
            "price_drop_count": len(drop_pcts),
            "avg_drop_pct": avg_drop_pct,
        },
        "adjustments": adjustments,
        "comparables": comparables,
        "all_map_points": all_map_points,
        "neighborhoods": sorted({x["neighborhood"] for x in pool if x.get("neighborhood")}),
    }
