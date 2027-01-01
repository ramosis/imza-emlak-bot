from __future__ import annotations

from statistics import median
from typing import Any, Dict, List

from services.normalizer import (
    normalize_listing_type,
    normalize_property_type,
    rooms_match,
    tr_norm,
)
from services.market.sqm_and_rows import (
    AGE_BUCKET_LABELS,
    _collect_market_rows,
    _matches_age_filter,
)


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
        if age_bucket and not _matches_age_filter(row, age_bucket):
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

    # 2. Bina Yaşı kırılımı (0 Yaş Sıfır + 1-5 + 6-15 + 16+ ve 0 yaşa göre yıpranma eğrisi)
    age_groups: Dict[str, List[int]] = {}
    for r in filtered:
        af = r.get("age_fine") or r.get("age_bucket") or ""
        if af:
            age_groups.setdefault(af, []).append(r["pps"])
    zero_med = int(round(median(age_groups["0"]))) if age_groups.get("0") else (
        int(round(median(age_groups["1-5"]))) if age_groups.get("1-5") else 0
    )
    by_age = []
    for b in ("0", "1-5", "6-15", "16+"):
        if b not in age_groups:
            continue
        b_med = int(round(median(age_groups[b])))
        vs_zero = round(((b_med - zero_med) / float(zero_med)) * 100.0) if (zero_med > 0 and b != "0") else 0
        by_age.append(
            {
                "bucket": b,
                "label": AGE_BUCKET_LABELS[b],
                "count": len(age_groups[b]),
                "median_m2": b_med,
                "avg_m2": int(round(sum(age_groups[b]) / len(age_groups[b]))),
                "vs_zero_pct": int(vs_zero),
            }
        )

    # 2b. Mahalle Ayrışması (Kütahya Geneline Göre) & Eski Bina Popülaritesi
    global_med_pre = int(round(median(all_pps))) if all_pps else 0
    neighborhood_insights: List[Dict[str, Any]] = []
    for nb_row in by_neighborhood:
        nb_name = nb_row["neighborhood"]
        grp = nb_groups.get(nb_name, [])
        if len(grp) < 2:
            continue
        nb_med = nb_row["median_m2"]
        vs_city = round(((nb_med - global_med_pre) / float(global_med_pre)) * 100.0) if global_med_pre > 0 else 0
        new_vals = [g["pps"] for g in grp if g.get("age_bucket") == "0-5"]
        old_vals = [g["pps"] for g in grp if g.get("age_bucket") == "16+"]
        new_m2 = int(round(median(new_vals))) if new_vals else 0
        old_m2 = int(round(median(old_vals))) if old_vals else 0
        gap_pct = round(((new_m2 - old_m2) / float(new_m2)) * 100.0) if (new_m2 > 0 and old_m2 > 0) else None
        rent_m2 = rent_med_by_nb.get(nb_name, 0) if lt_f == "satilik" else 0
        old_amort = round(old_m2 / (rent_m2 * 12.0), 1) if (old_m2 > 0 and rent_m2 > 0) else 0.0

        pop_label = ""
        if gap_pct is not None:
            if gap_pct <= 22 or (old_amort > 0 and old_amort <= 14.0):
                pop_label = "🔥 Eski Bina Güçlü"
            elif gap_pct >= 40:
                pop_label = "🧊 Yeni Bina Odaklı"
            else:
                pop_label = "⚖️ Dengeli"
        elif old_amort > 0:
            pop_label = "🔥 Yatırımlık / Hızlı Kira" if old_amort <= 14.0 else "⚖️ Dengeli"

        neighborhood_insights.append(
            {
                "neighborhood": nb_name,
                "count": len(grp),
                "median_m2": nb_med,
                "vs_city_pct": int(vs_city),
                "new_m2": new_m2,
                "old_m2": old_m2,
                "new_old_gap_pct": int(gap_pct) if gap_pct is not None else None,
                "old_amort_years": old_amort,
                "old_popularity_label": pop_label,
            }
        )
    neighborhood_insights.sort(key=lambda x: (-x["count"], -x["vs_city_pct"]))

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
                    "sqm_kind": r.get("sqm_kind") or "",
                    "net_sqm": int(r.get("net_sqm") or 0),
                    "gross_sqm": int(r.get("gross_sqm") or 0),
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
        "builder": sum(1 for r in filtered if r["source"] == "builder"),
        "bank": sum(1 for r in filtered if r["source"] == "bank"),
        "portfolio": sum(1 for r in filtered if r["source"] == "portfolio"),
    }

    eff_sqm_mode = str(sqm_mode or "auto").strip().lower()
    return {
        "filters": {
            "listing_type": lt_f or "all",
            "property_type": pt_f or "Tümü",
            "age_bucket": age_bucket,
            "in_site": in_site,
            "rooms": rooms,
            "sqm_mode": eff_sqm_mode,
            "days": int(days or 0),
            "source": str(source_filter or "all"),
        },
        "summary": {
            "total_samples": len(filtered),
            "source_counts": src_counts,
            "sqm_mode": eff_sqm_mode,
            "sqm_summary": {
                "exact_net": sum(1 for r in filtered if r.get("sqm_kind") == "net"),
                "exact_gross": sum(1 for r in filtered if r.get("sqm_kind") == "gross"),
                "est_converted": sum(1 for r in filtered if r.get("sqm_kind") in ("est_net", "est_gross")),
                "land": sum(1 for r in filtered if r.get("sqm_kind") == "land"),
            },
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
        "neighborhood_insights": neighborhood_insights[:25],
        "by_age": by_age,
        "by_builder": by_builder[:20],
        "by_feature": by_feature[:16],
        "map_points": map_points,
    }

