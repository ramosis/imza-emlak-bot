from __future__ import annotations

import re
from datetime import datetime, timedelta
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from services.hook_extractor import extract_listing_hooks
from services.normalizer import (
    normalize_listing_type,
    normalize_neighborhood,
    normalize_property_type,
    rooms_match,
    tr_norm,
)

AGE_BUCKET_LABELS = {
    "0-5": "0–5 Yaş (Yeni)",
    "6-15": "6–15 Yaş (Orta)",
    "16+": "16+ Yaş (Eski)",
}


def classify_age_bucket(raw_age: str) -> str:
    """Bina yaşı metnini 3 standart yaş segmentine ('0-5', '6-15', '16+') indirger."""
    txt = tr_norm(str(raw_age or ""))
    if not txt or "belirtilmemis" in txt:
        return ""
    if "sifir" in txt or txt.startswith("0") or "oturuma" in txt or "yapim" in txt:
        return "0-5"
    nums = [int(x) for x in re.findall(r"\d+", txt)]
    if not nums:
        return ""
    val = nums[0]
    if len(nums) >= 2 and nums[1] >= nums[0]:
        val = int(round((nums[0] + nums[1]) / 2))
    if val <= 5:
        return "0-5"
    if val <= 15:
        return "6-15"
    return "16+"


def detect_in_site(row: Dict[str, Any]) -> bool:
    """İlanın site içi / sosyal imkanlı olup olmadığını belirler."""
    return bool(extract_listing_hooks(row)["in_site"])


def _extract_effective_sqm(row: Dict[str, Any], sqm_mode: str = "auto") -> int:
    net_m2 = int(row.get("net_sqm") or 0)
    gross_m2 = int(row.get("gross_sqm") or 0)
    area_m2 = int(row.get("area_sqm") or 0)
    if sqm_mode == "net":
        return net_m2 or area_m2 or gross_m2
    if sqm_mode == "gross":
        return gross_m2 or area_m2 or net_m2
    return net_m2 or gross_m2 or area_m2


def _extract_rooms_from_row(row: Dict[str, Any]) -> str:
    for k in ("rooms", "specs_text", "title"):
        raw = str(row.get(k) or "")
        if not raw:
            continue
        low = tr_norm(raw)
        if "studyo" in low or "studio" in low or "1+0" in low or "0+1" in low:
            return "1+0"
        m = re.search(r"(\d+)\s*\+\s*(\d+)", low)
        if m:
            return f"{m.group(1)}+{m.group(2)}"
    return ""


def _extract_age_from_row(row: Dict[str, Any]) -> str:
    raw = str(row.get("building_age") or "").strip()
    if raw:
        return classify_age_bucket(raw)
    specs = str(row.get("specs_text") or "")
    m = re.search(r"ya[şs]\s*[:\-]?\s*([0-9]+\s*(?:-\s*[0-9]+)?|sıfır|0)", specs, re.IGNORECASE)
    if m:
        return classify_age_bucket(m.group(1))
    return ""


def _valid_pps(pps: float, lt: str) -> bool:
    if lt == "kiralik":
        return 25.0 <= pps <= 3_500.0
    if lt in ("devren_kiralik", "devren_satilik", "kat_karsiligi"):
        return 500.0 <= pps <= 300_000.0
    return 4_000.0 <= pps <= 300_000.0


def _is_agency_row(row: Dict[str, Any]) -> bool:
    st = str(row.get("status") or "").lower()
    if st == "emlak_ofisi":
        return True
    stype = str(row.get("seller_type") or "").lower()
    return any(k in stype for k in ("emlak", "ofis", "firma", "mağaza", "magaza"))


def _collect_market_rows(
    db_obj: Any,
    sqm_mode: str = "auto",
    days: int = 0,
    source_filter: str = "all",
) -> List[Dict[str, Any]]:
    cutoff_iso = (
        (datetime.now() - timedelta(days=int(days))).isoformat(timespec="seconds")
        if int(days or 0) > 0
        else ""
    )
    src_f = str(source_filter or "all").strip().lower()
    rows: List[Dict[str, Any]] = []
    with db_obj.connect() as conn:
        prop_rows = conn.execute(
            "SELECT * FROM properties WHERE status != 'pasif' AND price > 0"
        ).fetchall()
        fsbo_rows = conn.execute(
            "SELECT * FROM fsbo_leads WHERE status != 'yayinda_degil' AND price > 0"
        ).fetchall()

    for r in prop_rows:
        d = dict(r)
        if src_f not in ("", "all", "portfolio"):
            continue
        price_ts = str(d.get("price_updated_at") or d.get("created_at") or "").strip()
        if cutoff_iso and price_ts and price_ts < cutoff_iso:
            continue
        sqm = _extract_effective_sqm(d, sqm_mode)
        if sqm < 15:
            continue
        lt = normalize_listing_type(str(d.get("listing_type") or ""), int(d.get("price") or 0)) or "satilik"
        pps = float(d["price"]) / float(sqm)
        if not _valid_pps(pps, lt):
            continue
        nb = normalize_neighborhood(str(d.get("neighborhood") or ""))
        pt = normalize_property_type(str(d.get("property_type") or "Daire"))
        hmeta = extract_listing_hooks(d)
        rows.append(
            {
                "id": int(d["id"]),
                "source": "portfolio",
                "title": d.get("title") or d.get("code") or "",
                "neighborhood": nb,
                "property_type": pt,
                "listing_type": lt,
                "rooms": _extract_rooms_from_row(d),
                "price": int(d["price"]),
                "price_date": price_ts[:10],
                "sqm": sqm,
                "pps": round(pps),
                "age_bucket": _extract_age_from_row(d),
                "in_site": hmeta["in_site"],
                "builder_name": hmeta["builder_name"],
                "hooks": hmeta["hooks"],
                "hook_keys": hmeta["keys"],
                "lat": float(d.get("lat") or 0),
                "lng": float(d.get("lng") or 0),
            }
        )

    for r in fsbo_rows:
        d = dict(r)
        row_src = "agency" if _is_agency_row(d) else "fsbo"
        if src_f not in ("", "all", row_src):
            continue
        price_ts = str(d.get("price_updated_at") or d.get("created_at") or "").strip()
        if cutoff_iso and price_ts and price_ts < cutoff_iso:
            continue
        sqm = _extract_effective_sqm(d, sqm_mode)
        if sqm < 15:
            continue
        blob = f"{d.get('listing_url') or ''} {d.get('title') or ''} {d.get('specs_text') or ''}"
        lt = normalize_listing_type(blob, int(d.get("price") or 0)) or "satilik"
        pps = float(d["price"]) / float(sqm)
        if not _valid_pps(pps, lt):
            continue
        nb = normalize_neighborhood(str(d.get("neighborhood_std") or d.get("neighborhood") or ""))
        if not nb and d.get("district"):
            parts = [p.strip() for p in str(d["district"]).split("/") if p.strip()]
            if len(parts) >= 3:
                nb = normalize_neighborhood(parts[-1])
        pt = normalize_property_type(str(d.get("property_type") or "Daire"))
        hmeta = extract_listing_hooks(d)
        rows.append(
            {
                "id": int(d["id"]),
                "source": row_src,
                "title": d.get("title") or d.get("owner_name") or ("Ofis İlanı" if row_src == "agency" else "FSBO"),
                "neighborhood": nb,
                "property_type": pt,
                "listing_type": lt,
                "rooms": _extract_rooms_from_row(d),
                "price": int(d["price"]),
                "price_date": price_ts[:10],
                "sqm": sqm,
                "pps": round(pps),
                "age_bucket": _extract_age_from_row(d),
                "in_site": hmeta["in_site"],
                "builder_name": hmeta["builder_name"],
                "hooks": hmeta["hooks"],
                "hook_keys": hmeta["keys"],
                "lat": float(d.get("lat") or 0),
                "lng": float(d.get("lng") or 0),
            }
        )
    return rows


def build_market_benchmarks(
    db_obj: Any, sqm_mode: str = "auto", days: int = 90
) -> Dict[Tuple[str, ...], Tuple[int, int]]:
    """
    Her (listing_type, property_type, neighborhood, age_bucket) ve genel (listing_type, property_type, neighborhood)
    kümesi için (medyan_tl_m2, örneklem_sayısı) haritası üretir.
    Varsayılan 90 günlük pencereyle güncel fiyatları esas alır.
    """
    rows = _collect_market_rows(db_obj, sqm_mode=sqm_mode, days=days)
    if not rows and days > 0:
        rows = _collect_market_rows(db_obj, sqm_mode=sqm_mode, days=0)
    buckets: Dict[Tuple[str, ...], List[int]] = {}
    for row in rows:
        nb = row["neighborhood"]
        if not nb:
            continue
        lt = row["listing_type"]
        pt = row["property_type"]
        buckets.setdefault((lt, pt, nb), []).append(row["pps"])
        if row["age_bucket"]:
            buckets.setdefault((lt, pt, nb, row["age_bucket"]), []).append(row["pps"])
    return {k: (int(round(median(vals))), len(vals)) for k, vals in buckets.items() if vals}


def evaluate_item_vs_market(
    item: Dict[str, Any],
    benchmarks: Dict[Tuple[str, ...], Tuple[int, int]],
    sqm_mode: str = "auto",
) -> Optional[Dict[str, Any]]:
    """Tek bir FSBO veya Portföy kaydını bulunduğu bölge (+ yaş segmenti) medyan m² değeriyle kıyaslar."""
    price = int(item.get("price") or 0)
    sqm = _extract_effective_sqm(item, sqm_mode)
    if price <= 0 or sqm < 15:
        return None
    blob = f"{item.get('listing_type') or ''} {item.get('listing_url') or item.get('url') or ''} {item.get('title') or ''}"
    lt = normalize_listing_type(blob, price) or "satilik"
    pps = float(price) / float(sqm)
    if not _valid_pps(pps, lt):
        return None
    nb = normalize_neighborhood(
        str(item.get("neighborhood_std") or item.get("neighborhood") or "")
    )
    if not nb and item.get("location_text"):
        parts = [p.strip() for p in str(item["location_text"]).split("/") if p.strip()]
        if len(parts) >= 3:
            nb = normalize_neighborhood(parts[-1])
    if not nb:
        return None
    pt = normalize_property_type(str(item.get("property_type") or "Daire"))
    age_b = _extract_age_from_row(item)

    bench = None
    bench_label = nb
    if age_b and (lt, pt, nb, age_b) in benchmarks and benchmarks[(lt, pt, nb, age_b)][1] >= 2:
        bench = benchmarks[(lt, pt, nb, age_b)]
        bench_label = f"{nb} • {AGE_BUCKET_LABELS.get(age_b, age_b)}"
    elif (lt, pt, nb) in benchmarks and benchmarks[(lt, pt, nb)][1] >= 2:
        bench = benchmarks[(lt, pt, nb)]
    if not bench:
        return None

    bench_med, cnt = bench
    if bench_med <= 0:
        return None
    delta_pct = round(((pps - bench_med) / bench_med) * 100.0)
    band = "deal" if delta_pct <= -12 else ("high" if delta_pct >= 15 else "fair")
    return {
        "price_per_sqm": int(round(pps)),
        "bench_median_m2": bench_med,
        "delta_pct": int(delta_pct),
        "band": band,
        "bench_label": bench_label,
        "sample_count": cnt,
    }


def compute_market_index(
    db_obj: Any,
    listing_type: str = "satilik",
    property_type: str = "Daire",
    age_bucket: str = "",
    in_site: str = "",
    rooms: str = "",
    sqm_mode: str = "auto",
    days: int = 0,
    source_filter: str = "all",
) -> Dict[str, Any]:
    """Kütahya Piyasa Radarı: mahalle, bina yaşı, site/sosyal imkan, müteahhit, dönem ve kaynak kırılımları."""
    all_rows = _collect_market_rows(
        db_obj, sqm_mode=sqm_mode, days=days, source_filter=source_filter
    )
    lt_f = normalize_listing_type(listing_type) if listing_type else ""
    pt_f = normalize_property_type(property_type) if property_type and tr_norm(property_type) != "tumu" else ""

    # Amortisman hesabı için kiralık mahalle medyanlarını önceden hazırla
    rent_by_nb: Dict[str, List[int]] = {}
    for row in all_rows:
        if row["listing_type"] == "kiralik" and row["neighborhood"]:
            if not pt_f or row["property_type"] == pt_f:
                rent_by_nb.setdefault(row["neighborhood"], []).append(row["pps"])
    rent_med_by_nb = {nb: int(round(median(vals))) for nb, vals in rent_by_nb.items() if vals}

    filtered: List[Dict[str, Any]] = []
    for row in all_rows:
        if lt_f and row["listing_type"] != lt_f:
            continue
        if pt_f and row["property_type"] != pt_f:
            continue
        if age_bucket and row["age_bucket"] != age_bucket:
            continue
        if in_site == "1" and not row["in_site"]:
            continue
        if in_site == "0" and row["in_site"]:
            continue
        if rooms and not rooms_match(row["rooms"], rooms):
            continue
        filtered.append(row)

    all_pps = [r["pps"] for r in filtered]
    site_pps = [r["pps"] for r in filtered if r["in_site"]]
    std_pps = [r["pps"] for r in filtered if not r["in_site"]]
    site_med = int(round(median(site_pps))) if site_pps else 0
    std_med = int(round(median(std_pps))) if std_pps else 0
    site_premium_pct = (
        round(((site_med - std_med) / std_med) * 100.0) if (site_med > 0 and std_med > 0) else 0
    )

    # 1. Mahalle bazlı endeks
    nb_groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in filtered:
        if r["neighborhood"]:
            nb_groups.setdefault(r["neighborhood"], []).append(r)

    by_neighborhood: List[Dict[str, Any]] = []
    nb_med_lookup: Dict[str, int] = {}
    for nb, grp in nb_groups.items():
        vals = [g["pps"] for g in grp]
        med_v = int(round(median(vals)))
        nb_med_lookup[nb] = med_v
        rent_m2 = rent_med_by_nb.get(nb, 0) if lt_f == "satilik" else 0
        amort_y = round(med_v / (rent_m2 * 12.0), 1) if (rent_m2 > 0 and med_v > 0) else 0.0
        by_neighborhood.append(
            {
                "neighborhood": nb,
                "count": len(grp),
                "median_m2": med_v,
                "avg_m2": int(round(sum(vals) / len(vals))),
                "min_m2": min(vals),
                "max_m2": max(vals),
                "avg_price": int(round(sum(g["price"] for g in grp) / len(grp))),
                "rent_median_m2": rent_m2,
                "amort_years": amort_y,
            }
        )
    by_neighborhood.sort(key=lambda x: (-x["median_m2"], -x["count"], x["neighborhood"]))

    # 2. Bina Yaşı kırılımı
    age_groups: Dict[str, List[int]] = {}
    for r in filtered:
        if r["age_bucket"]:
            age_groups.setdefault(r["age_bucket"], []).append(r["pps"])
    by_age = [
        {
            "bucket": b,
            "label": AGE_BUCKET_LABELS[b],
            "count": len(age_groups[b]),
            "median_m2": int(round(median(age_groups[b]))),
            "avg_m2": int(round(sum(age_groups[b]) / len(age_groups[b]))),
        }
        for b in ("0-5", "6-15", "16+")
        if b in age_groups
    ]

    # 3. Müteahhit / Proje kırılımı
    builder_groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in filtered:
        if r["builder_name"]:
            builder_groups.setdefault(r["builder_name"], []).append(r)
    by_builder = []
    for bname, grp in builder_groups.items():
        vals = [g["pps"] for g in grp]
        nbs = sorted({g["neighborhood"] for g in grp if g["neighborhood"]})
        by_builder.append(
            {
                "builder_name": bname,
                "count": len(grp),
                "median_m2": int(round(median(vals))),
                "avg_m2": int(round(sum(vals) / len(vals))),
                "neighborhoods": nbs[:4],
            }
        )
    by_builder.sort(key=lambda x: (-x["median_m2"], -x["count"], x["builder_name"]))

    # 3b. Özellik / Hook bazlı m² etkisi
    global_med = int(round(median(all_pps))) if all_pps else 0
    feat_groups: Dict[str, Dict[str, Any]] = {}
    for r in filtered:
        for h in r.get("hooks") or ():
            fk = h["key"]
            if fk in ("urgent", "swap", "negotiable"):
                continue
            fg = feat_groups.setdefault(fk, {"label": h["label"], "category": h["category"], "vals": []})
            fg["vals"].append(r["pps"])
    by_feature = []
    for fk, fg in feat_groups.items():
        vals = fg["vals"]
        if not vals:
            continue
        f_med = int(round(median(vals)))
        diff_pct = round(((f_med - global_med) / global_med) * 100.0) if global_med > 0 else 0
        by_feature.append(
            {
                "key": fk,
                "label": fg["label"],
                "category": fg["category"],
                "count": len(vals),
                "median_m2": f_med,
                "delta_pct": int(diff_pct),
            }
        )
    by_feature.sort(key=lambda x: (-x["count"], -x["delta_pct"]))

    # 4. Harita pinleri (koordinatı olan ilanlar)
    map_points: List[Dict[str, Any]] = []
    for r in filtered:
        if 35.0 <= r["lat"] <= 43.0 and 25.0 <= r["lng"] <= 46.0:
            bench = nb_med_lookup.get(r["neighborhood"]) or global_med
            delta = round(((r["pps"] - bench) / bench) * 100.0) if bench > 0 else 0
            band = "deal" if delta <= -12 else ("high" if delta >= 15 else "fair")
            map_points.append(
                {
                    "id": r["id"],
                    "source": r["source"],
                    "title": r["title"][:80],
                    "neighborhood": r["neighborhood"],
                    "property_type": r["property_type"],
                    "listing_type": r["listing_type"],
                    "price": r["price"],
                    "price_date": r.get("price_date") or "",
                    "sqm": r["sqm"],
                    "price_per_sqm": r["pps"],
                    "age_bucket": r["age_bucket"],
                    "in_site": r["in_site"],
                    "builder_name": r["builder_name"],
                    "lat": r["lat"],
                    "lng": r["lng"],
                    "delta_pct": int(delta),
                    "band": band,
                }
            )
            if len(map_points) >= 250:
                break

    src_counts = {
        "fsbo": sum(1 for r in filtered if r["source"] == "fsbo"),
        "agency": sum(1 for r in filtered if r["source"] == "agency"),
        "portfolio": sum(1 for r in filtered if r["source"] == "portfolio"),
    }

    return {
        "filters": {
            "listing_type": lt_f or "all",
            "property_type": pt_f or "Tümü",
            "age_bucket": age_bucket,
            "in_site": in_site,
            "rooms": rooms,
            "days": int(days or 0),
            "source": str(source_filter or "all"),
        },
        "summary": {
            "total_samples": len(filtered),
            "source_counts": src_counts,
            "days": int(days or 0),
            "median_m2": global_med,
            "avg_m2": int(round(sum(all_pps) / len(all_pps))) if all_pps else 0,
            "min_m2": min(all_pps) if all_pps else 0,
            "max_m2": max(all_pps) if all_pps else 0,
            "site_count": len(site_pps),
            "site_median_m2": site_med,
            "std_count": len(std_pps),
            "std_median_m2": std_med,
            "site_premium_pct": int(site_premium_pct),
            "mapped_count": len(map_points),
        },
        "by_neighborhood": by_neighborhood[:40],
        "by_age": by_age,
        "by_builder": by_builder[:20],
        "by_feature": by_feature[:16],
        "map_points": map_points,
    }
