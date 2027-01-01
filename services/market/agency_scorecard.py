from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from services.market.sqm_and_rows import (
    _classify_fsbo_source,
    _valid_pps,
    extract_sqm_info,
)
from services.normalizer import (
    normalize_listing_type,
    normalize_neighborhood,
    normalize_property_type,
    parse_location_text,
    tr_norm,
)

_TR_MONTHS = {
    "ocak": 1,
    "subat": 2,
    "mart": 3,
    "nisan": 4,
    "mayis": 5,
    "haziran": 6,
    "temmuz": 7,
    "agustos": 8,
    "eylul": 9,
    "ekim": 10,
    "kasim": 11,
    "aralik": 12,
}

_PLACEHOLDER_FIRMS = {
    "",
    "-",
    "ilan sahibi",
    "mulk sahibi",
    "sahibinden",
    "bilinmiyor",
    "emlak ofisi",
    "emlak ofisi / firma",
    "ofis ilani",
    "yayinda degil",
}


def parse_listing_start_date(raw_listing_date: str, created_at: str = "", today: Optional[date] = None) -> Optional[date]:
    """Sahibinden Türkçe ilan tarihini ('25 Aralık 2026', '12.11.2026', 'Bugün', 'Dün') date nesnesine çevirir."""
    ref = today or date.today()
    s = tr_norm(str(raw_listing_date or "")).strip()
    if s:
        if "bugun" in s:
            return ref
        if "dun" in s:
            return ref - timedelta(days=1)
        m_iso = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
        if m_iso:
            try:
                return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            except ValueError:
                pass
        m_dot = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
        if m_dot:
            try:
                return date(int(m_dot.group(3)), int(m_dot.group(2)), int(m_dot.group(1)))
            except ValueError:
                pass
        m_word = re.search(r"(\d{1,2})\s+([a-z]+)\s*(\d{4})?", s)
        if m_word and m_word.group(2) in _TR_MONTHS:
            day_v = int(m_word.group(1))
            mon_v = _TR_MONTHS[m_word.group(2)]
            yr_v = int(m_word.group(3)) if m_word.group(3) else ref.year
            try:
                cand = date(yr_v, mon_v, day_v)
                if not m_word.group(3) and cand > ref + timedelta(days=2):
                    cand = date(yr_v - 1, mon_v, day_v)
                return cand
            except ValueError:
                pass

    ca = str(created_at or "").strip()[:10]
    if len(ca) == 10:
        try:
            return date.fromisoformat(ca)
        except ValueError:
            pass
    return None


def _extract_agency_name(row: Dict[str, Any]) -> str:
    """'ABC Emlak — Ahmet Yılmaz' biçiminden yalnızca firma/ofis adını ayırır."""
    adv = re.sub(r"\s+", " ", str(row.get("advertiser_name") or "").strip())
    if adv:
        head = re.split(r"\s*[—–]\s*|\s+-\s+", adv, maxsplit=1)[0].strip()
        if head and tr_norm(head) not in _PLACEHOLDER_FIRMS:
            return head[:80]
    own = re.sub(r"\s+", " ", str(row.get("owner_name") or "").strip())
    title = re.sub(r"\s+", " ", str(row.get("title") or "").strip())
    own_n = tr_norm(own)
    if own and own_n not in _PLACEHOLDER_FIRMS and (not title or own_n != tr_norm(title)[: len(own_n)]):
        head = re.split(r"\s*[—–]\s*|\s+-\s+", own, maxsplit=1)[0].strip()
        if head and tr_norm(head) not in _PLACEHOLDER_FIRMS:
            return head[:80]
    return ""


def _behavior_tag(total: int, inactive: int, avg_days: float, drop_count: int, rise_count: int, drop_rate_pct: int) -> str:
    if drop_count >= 3 or (drop_count >= 1 and drop_rate_pct >= 25):
        return "📉 Sık İndirim Yapan"
    if total >= 4 and inactive / float(total) >= 0.35:
        return "⚡ Hızlı İlan Devri"
    if avg_days >= 60 and drop_count == 0 and total >= 2:
        return "⏳ Uzun Süre Bekleten"
    if rise_count >= 2 and drop_count == 0:
        return "📈 Fiyat Artıran"
    if drop_count == 0 and total >= 3:
        return "🔒 Fiyatı Sabit Tutan"
    return "⚖️ Dengeli"


def _fetch_price_history_bulk(conn: Any, entity_ids: List[int]) -> Dict[int, List[Tuple[int, str]]]:
    if not entity_ids:
        return {}
    grouped: Dict[int, List[Tuple[int, str]]] = {}
    for start in range(0, len(entity_ids), 900):
        chunk = entity_ids[start : start + 900]
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"""
            SELECT entity_id, price, recorded_at
            FROM listing_price_history
            WHERE entity_type = 'fsbo' AND entity_id IN ({ph})
            ORDER BY entity_id ASC, id ASC
            """,
            chunk,
        ).fetchall()
        for r in rows:
            grouped.setdefault(int(r[0]), []).append((int(r[1]), str(r[2] or "")))
    return grouped


def compute_agency_scorecard(
    db_obj: Any,
    listing_type: str = "",
    property_type: str = "",
    sqm_mode: str = "net",
    days: int = 0,
    q: str = "",
    sort_by: str = "count",
    min_listings: int = 1,
    limit: int = 40,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Emlak Firması Karnesi:
    Her ofis için toplam/aktif/kalkan ilan sayısı, ortalama/medyan ilanda kalma süresi,
    fiyat indirimi/artışı sıklığı, ortalama indirim oranı ve medyan TL/m² üretir.
    """
    ref_today = today or date.today()
    cutoff_iso = (
        (datetime.combine(ref_today, datetime.min.time()) - timedelta(days=int(days))).isoformat(timespec="seconds")
        if int(days or 0) > 0
        else ""
    )
    lt_f = normalize_listing_type(listing_type) if listing_type and tr_norm(listing_type) != "all" else ""
    pt_f = normalize_property_type(property_type) if property_type and tr_norm(property_type) not in ("tumu", "all") else ""
    eff_sqm_mode = str(sqm_mode or "net").strip().lower()
    if eff_sqm_mode not in ("net", "gross", "auto"):
        eff_sqm_mode = "net"
    q_norm = tr_norm(str(q or "").strip())

    with db_obj.connect() as conn:
        raw_rows = conn.execute(
            """
            SELECT id, title, owner_name, advertiser_name, seller_type, status,
                   district, neighborhood, neighborhood_std, property_type,
                   price, gross_sqm, net_sqm, listing_url, specs_text,
                   listing_date, created_at, price_updated_at
            FROM fsbo_leads
            WHERE price > 0
            ORDER BY id DESC
            """
        ).fetchall()

        agency_rows: List[Dict[str, Any]] = []
        for r in raw_rows:
            d = dict(r)
            src = _classify_fsbo_source(d)
            if src not in ("agency", "builder", "bank"):
                continue
            price_ts = str(d.get("price_updated_at") or d.get("created_at") or "")
            if cutoff_iso and price_ts and price_ts < cutoff_iso:
                continue
            pt = normalize_property_type(str(d.get("property_type") or "Daire"))
            if pt_f and pt != pt_f:
                continue
            blob = f"{d.get('listing_url') or ''} {d.get('title') or ''} {d.get('specs_text') or ''}"
            lt = normalize_listing_type(blob, int(d.get("price") or 0)) or "satilik"
            if lt_f and lt != lt_f:
                continue
            d["_src"] = src
            d["_pt"] = pt
            d["_lt"] = lt
            agency_rows.append(d)

        hist_map = _fetch_price_history_bulk(conn, [int(r["id"]) for r in agency_rows])

    groups: Dict[str, Dict[str, Any]] = {}
    unnamed_count = 0

    for d in agency_rows:
        firm_name = _extract_agency_name(d)
        if not firm_name:
            unnamed_count += 1
            continue
        key = tr_norm(firm_name)
        g = groups.setdefault(
            key,
            {
                "name_counts": Counter(),
                "src_counts": Counter(),
                "nb_counts": Counter(),
                "total": 0,
                "active": 0,
                "inactive": 0,
                "durations": [],
                "pps_vals": [],
                "drop_count": 0,
                "rise_count": 0,
                "drop_pcts": [],
                "recent_drops": [],
            },
        )
        g["name_counts"][firm_name] += 1
        g["src_counts"][d["_src"]] += 1
        g["total"] += 1

        st = str(d.get("status") or "").lower()
        is_inactive = st == "yayinda_degil" or "yayinda degil" in tr_norm(str(d.get("seller_type") or ""))
        if is_inactive:
            g["inactive"] += 1
        else:
            g["active"] += 1

        nb = normalize_neighborhood(
            str(d.get("neighborhood_std") or d.get("neighborhood") or "")
            or parse_location_text(str(d.get("district") or "")).get("neighborhood")
            or ""
        )
        if nb:
            g["nb_counts"][nb] += 1

        start_dt = parse_listing_start_date(str(d.get("listing_date") or ""), str(d.get("created_at") or ""), today=ref_today)
        if start_dt:
            end_dt = ref_today
            if is_inactive:
                pu = str(d.get("price_updated_at") or d.get("created_at") or "")[:10]
                if len(pu) == 10:
                    try:
                        end_dt = max(start_dt, date.fromisoformat(pu))
                    except ValueError:
                        end_dt = ref_today
            g["durations"].append(max(0, (end_dt - start_dt).days))

        sqm, _ = extract_sqm_info(d, sqm_mode=eff_sqm_mode, pt=d["_pt"])
        if sqm >= 15:
            pps = float(d["price"]) / float(sqm)
            if _valid_pps(pps, d["_lt"], d["_pt"]):
                g["pps_vals"].append(int(round(pps)))

        pts = hist_map.get(int(d["id"])) or []
        if len(pts) >= 2:
            first_p = pts[0][0]
            last_p = pts[-1][0]
            if first_p > 0 and last_p != first_p:
                net_pct = round(((last_p - first_p) / float(first_p)) * 100.0, 1)
                if last_p < first_p:
                    g["drop_count"] += 1
                    g["drop_pcts"].append(net_pct)
                    g["recent_drops"].append(
                        {
                            "id": int(d["id"]),
                            "title": str(d.get("title") or "")[:60],
                            "prev_price": first_p,
                            "current_price": last_p,
                            "delta_pct": int(round(net_pct)),
                            "url": str(d.get("listing_url") or ""),
                        }
                    )
                else:
                    g["rise_count"] += 1

    firms: List[Dict[str, Any]] = []
    all_durations: List[int] = []
    total_dropped_listings = 0
    total_listings_named = 0
    total_active_named = 0
    total_inactive_named = 0

    for g in groups.values():
        total = g["total"]
        if total < max(1, int(min_listings or 1)):
            continue
        display_name = g["name_counts"].most_common(1)[0][0]
        nbs = [n for n, _ in g["nb_counts"].most_common(4)]
        if q_norm and q_norm not in tr_norm(display_name) and not any(q_norm in tr_norm(n) for n in nbs):
            continue
        durs = g["durations"]
        avg_d = round(sum(durs) / len(durs), 1) if durs else 0.0
        med_d = int(round(median(durs))) if durs else 0
        max_d = max(durs) if durs else 0
        drop_cnt = g["drop_count"]
        rise_cnt = g["rise_count"]
        drop_rate = int(round((drop_cnt / float(total)) * 100.0)) if total else 0
        rise_rate = int(round((rise_cnt / float(total)) * 100.0)) if total else 0
        avg_drop_pct = round(sum(g["drop_pcts"]) / len(g["drop_pcts"]), 1) if g["drop_pcts"] else 0.0
        med_pps = int(round(median(g["pps_vals"]))) if g["pps_vals"] else 0
        top_src = g["src_counts"].most_common(1)[0][0]

        all_durations.extend(durs)
        total_dropped_listings += drop_cnt
        total_listings_named += total
        total_active_named += g["active"]
        total_inactive_named += g["inactive"]

        firms.append(
            {
                "agency_name": display_name,
                "source": top_src,
                "total_listings": total,
                "active_listings": g["active"],
                "inactive_listings": g["inactive"],
                "avg_days": avg_d,
                "median_days": med_d,
                "max_days": max_d,
                "drop_count": drop_cnt,
                "rise_count": rise_cnt,
                "stable_count": max(0, total - drop_cnt - rise_cnt),
                "drop_rate_pct": drop_rate,
                "rise_rate_pct": rise_rate,
                "avg_drop_pct": avg_drop_pct,
                "median_pps": med_pps,
                "neighborhoods": nbs,
                "behavior_tag": _behavior_tag(total, g["inactive"], avg_d, drop_cnt, rise_cnt, drop_rate),
                "recent_drops": g["recent_drops"][:3],
            }
        )

    sk = str(sort_by or "count").strip().lower()
    if sk == "drops":
        firms.sort(key=lambda x: (-x["drop_count"], -x["drop_rate_pct"], x["avg_drop_pct"], -x["total_listings"]))
    elif sk == "days":
        firms.sort(key=lambda x: (-x["avg_days"], -x["total_listings"], x["agency_name"]))
    elif sk == "pps":
        firms.sort(key=lambda x: (-x["median_pps"], -x["total_listings"], x["agency_name"]))
    else:
        firms.sort(key=lambda x: (-x["total_listings"], -x["drop_count"], -x["avg_days"], x["agency_name"]))

    return {
        "ok": True,
        "filters": {
            "listing_type": lt_f or "all",
            "property_type": pt_f or "Tümü",
            "sqm_mode": eff_sqm_mode,
            "days": int(days or 0),
            "sort": sk,
            "q": str(q or "").strip(),
        },
        "summary": {
            "total_firms": len(firms),
            "total_listings": total_listings_named,
            "active_listings": total_active_named,
            "inactive_listings": total_inactive_named,
            "avg_days_all": round(sum(all_durations) / len(all_durations), 1) if all_durations else 0.0,
            "firms_with_drops": sum(1 for f in firms if f["drop_count"] > 0),
            "total_dropped_listings": total_dropped_listings,
            "overall_drop_rate_pct": int(round((total_dropped_listings / float(total_listings_named)) * 100.0))
            if total_listings_named
            else 0,
            "unnamed_count": unnamed_count,
        },
        "firms": firms[: max(1, min(100, int(limit or 40)))],
    }
