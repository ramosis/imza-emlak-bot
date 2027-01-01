from __future__ import annotations

import math
import re
import time
from datetime import datetime, timedelta
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from services.hook_extractor import extract_listing_hooks
from services.normalizer import (
    PROPERTY_CATEGORY_GROUPS,
    normalize_listing_type,
    normalize_neighborhood,
    normalize_property_type,
    rooms_match,
    tr_norm,
)

AGE_BUCKET_LABELS = {
    "0": "0 Yaş (Sıfır)",
    "1-5": "1–5 Yaş (Genç)",
    "0-5": "0–5 Yaş (Yeni)",
    "6-15": "6–15 Yaş (Orta)",
    "16+": "16+ Yaş (Eski)",
}

# Kütahya Merkez mahalle merkez koordinatları (yalnızca haritada tıklanan noktanın
# hangi mahalleye düştüğünü bulmak için kullanılır; ilanlara sahte GPS pin atılmaz)
KUTAHYA_NEIGHBORHOOD_CENTERS: Dict[str, Tuple[float, float]] = {
    "Alipaşa": (39.4235, 29.9835),
    "Cumhuriyet": (39.4205, 29.9855),
    "Meydan": (39.4222, 29.9808),
    "Saray": (39.4200, 29.9785),
    "Servi": (39.4182, 29.9815),
    "Balıklı": (39.4170, 29.9840),
    "Pirler": (39.4158, 29.9780),
    "Sultaniye": (39.4148, 29.9825),
    "Mecidiye": (39.4188, 29.9745),
    "Cedit": (39.4242, 29.9755),
    "Laleli": (39.4262, 29.9790),
    "Dumlupınar": (39.4278, 29.9895),
    "Fatih": (39.4265, 29.9975),
    "Yenidoğan": (39.4310, 29.9845),
    "Bahçelievler": (39.4192, 29.9920),
    "Gaybiefendi": (39.4295, 29.9735),
    "Yıldırım Beyazıt": (39.4355, 29.9795),
    "100. Yıl": (39.4165, 29.9965),
    "75. Yıl": (39.4230, 30.0040),
    "Fuatpaşa": (39.4335, 29.9985),
    "Yunusemre": (39.4385, 29.9910),
    "Vefa": (39.4375, 29.9690),
    "Maltepe": (39.4135, 29.9900),
    "Hamidiye": (39.4145, 29.9715),
    "Osmangazi": (39.4095, 29.9845),
    "Sultanbağı": (39.4110, 29.9755),
    "Okmeydanı": (39.4150, 29.9665),
    "Ziraat": (39.4245, 29.9680),
    "Zafertepe": (39.4055, 29.9955),
    "Evliya Çelebi": (39.4360, 30.0110),
    "Akkent": (39.4465, 29.9640),
    "Bölücek": (39.4610, 29.9460),
    "Parmakören": (39.4480, 29.9870),
    "Hilalkent": (39.4430, 29.9750),
    "Sporkent": (39.4305, 29.9935),
    "İnköy": (39.4520, 29.9210),
    "Yoncalı": (39.4765, 29.8820),
    "Alayunt": (39.4485, 30.0560),
    "Çalca": (39.4180, 30.0680),
    "Organize Sanayi": (39.4390, 30.0620),
    "Enne": (39.4750, 29.9620),
    "Bozcahöyük": (39.4920, 29.9550),
    "Gazi Kemal": (39.4238, 29.9862),
    "Kirazpınar": (39.4060, 29.9650),
    "Lala Hüseyin Paşa": (39.4195, 29.9868),
    "İstiklal": (39.4228, 29.9722),
    "Perli": (39.4395, 30.0250),
    "Cemalettin": (39.4175, 29.9865),
    "30 Ağustos": (39.4125, 29.9990),
    "Siner": (39.4325, 29.9585),
    "Mehmet Akif Ersoy": (39.4120, 29.9950),
    "Hacıazizler": (39.4030, 29.9850),
    "Börekçiler": (39.4190, 29.9765),
    "Çamlıca": (39.4085, 29.9790),
    "Geven": (39.4420, 29.9350),
    "Gültepe": (39.4255, 29.9920),
    "Samanpazarı": (39.4210, 29.9750),
    "Çöğürler": (39.3890, 30.0420),
}


def _nearest_kutahya_neighborhood(lat: float, lng: float, max_dist_m: int = 3500) -> str:
    """Haritada tıklanan koordinata en yakın Kütahya mahallesini döndürür."""
    best_nb = ""
    best_d = max_dist_m + 1
    for nb, (clat, clng) in KUTAHYA_NEIGHBORHOOD_CENTERS.items():
        d = _haversine_m(lat, lng, clat, clng)
        if d < best_d:
            best_d = d
            best_nb = nb
    return best_nb if best_d <= max_dist_m else ""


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


def classify_age_fine(raw_age: str) -> str:
    """Bina yaşını 4 ayrıntılı segmente ('0', '1-5', '6-15', '16+') ayırır."""
    txt = tr_norm(str(raw_age or ""))
    if not txt or "belirtilmemis" in txt:
        return ""
    if "sifir" in txt or "yapim" in txt or "oturuma" in txt or re.fullmatch(r"0(?:\s*\(oturuma.*\))?", txt):
        return "0"
    nums = [int(x) for x in re.findall(r"\d+", txt)]
    if not nums:
        return ""
    if nums[0] == 0 and (len(nums) == 1 or nums[1] == 0):
        return "0"
    val = nums[0]
    if len(nums) >= 2 and nums[1] >= nums[0]:
        val = int(round((nums[0] + nums[1]) / 2))
    if val <= 5:
        return "1-5"
    if val <= 15:
        return "6-15"
    return "16+"


def _extract_age_fine_from_row(row: Dict[str, Any]) -> str:
    raw = str(row.get("building_age") or "").strip()
    if raw:
        return classify_age_fine(raw)
    specs = str(row.get("specs_text") or "")
    m = re.search(r"ya[şs]\s*[:\-]?\s*([0-9]+\s*(?:-\s*[0-9]+)?|sıfır|0)", specs, re.IGNORECASE)
    if m:
        return classify_age_fine(m.group(1))
    return ""


def _matches_age_filter(row: Dict[str, Any], age_filter: str) -> bool:
    if not age_filter:
        return True
    if age_filter in ("0", "1-5"):
        return row.get("age_fine") == age_filter
    return row.get("age_bucket") == age_filter


def detect_in_site(row: Dict[str, Any]) -> bool:
    """İlanın site içi / sosyal imkanlı olup olmadığını belirler."""
    return bool(extract_listing_hooks(row)["in_site"])


RESIDENTIAL_NET_TO_GROSS = 0.875
_RESIDENTIAL_SQM_TYPES = {
    "Daire",
    "Rezidans",
    "Villa",
    "Müstakil Ev",
    "Yazlık",
    "Yalı",
    "Çiftlik Evi",
    "Bina",
}
_COMMERCIAL_SQM_TYPES = {
    "İş Yeri",
    "Dükkan & Mağaza",
    "Depo",
    "Fabrika & Atölye",
    "Turistik Tesis",
}


def extract_sqm_info(row: Dict[str, Any], sqm_mode: str = "auto", pt: str = "") -> Tuple[int, str]:
    """
    İlandan seçilen moda göre efektif m² ve kaynak etiketini döner.
    Etiketler: 'land' | 'net' | 'est_net' | 'gross' | 'est_gross' | 'area'
    """
    pt_raw = str(pt or row.get("property_type") or "").strip()
    pt_norm = normalize_property_type(pt_raw) if pt_raw else ""
    net_m2 = int(row.get("net_sqm") or 0)
    gross_m2 = int(row.get("gross_sqm") or 0)
    area_m2 = int(row.get("area_sqm") or 0)
    if pt_norm in _LAND_TYPES:
        return (area_m2 or gross_m2 or net_m2), "land"

    mode = str(sqm_mode or "auto").strip().lower()
    is_commercial = pt_norm in _COMMERCIAL_SQM_TYPES
    if mode == "net":
        if net_m2 > 0:
            return net_m2, "net"
        if gross_m2 > 0:
            if not is_commercial:
                return max(1, int(round(gross_m2 * RESIDENTIAL_NET_TO_GROSS))), "est_net"
            return gross_m2, "gross"
        if area_m2 > 0:
            return area_m2, "area"
        return 0, "area"
    if mode == "gross":
        if gross_m2 > 0:
            return gross_m2, "gross"
        if net_m2 > 0:
            if not is_commercial:
                return max(1, int(round(net_m2 / RESIDENTIAL_NET_TO_GROSS))), "est_gross"
            return net_m2, "net"
        if area_m2 > 0:
            return area_m2, "area"
        return 0, "area"

    if net_m2 > 0:
        return net_m2, "net"
    if gross_m2 > 0:
        return gross_m2, "gross"
    if area_m2 > 0:
        return area_m2, "area"
    return 0, "area"


def _extract_effective_sqm(row: Dict[str, Any], sqm_mode: str = "auto", pt: str = "") -> int:
    sqm, _ = extract_sqm_info(row, sqm_mode=sqm_mode, pt=pt)
    return sqm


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


_LAND_TYPES = {"Arsa", "Tarla", "Bağ & Bahçe", "Zeytinlik"}


def _valid_pps(pps: float, lt: str, pt: str = "") -> bool:
    if pt in _LAND_TYPES and lt in ("satilik", "devren_satilik", "kat_karsiligi"):
        # Tarla/arsa m² fiyatları konuttan çok düşük olabilir (köy tarlası ~30-500 TL/m²)
        return 10.0 <= pps <= 300_000.0
    if lt == "gunluk_kiralik":
        return 10.0 <= pps <= 2_500.0
    if lt == "kiralik":
        return 25.0 <= pps <= 3_500.0
    if lt in ("devren_kiralik", "devren_satilik", "kat_karsiligi"):
        return 500.0 <= pps <= 300_000.0
    return 4_000.0 <= pps <= 300_000.0


_AREA_BANDS = {
    "0-500": (0, 500),
    "500-2000": (500, 2000),
    "2000-10000": (2000, 10000),
    "10000+": (10000, 10**9),
}


def _area_band_ok(sqm: int, band: str) -> bool:
    rng = _AREA_BANDS.get(str(band or "").strip())
    if not rng:
        return True
    return rng[0] <= int(sqm or 0) < rng[1]


def _land_flags(row: Dict[str, Any], pt: str) -> Tuple[str, str]:
    """Arsa/tarla ilanından imar durumu ('imarli'|'ticari'|'sanayi'|'imarsiz'|'') ve tapu türünü ('mustakil'|'hisseli'|'') çıkarır."""
    if pt not in _LAND_TYPES:
        return "", ""
    blob = tr_norm(
        f"{row.get('title') or ''} {row.get('zoning_status') or ''} {row.get('description') or ''} {row.get('specs_text') or ''} {row.get('features') or ''}"
    )
    deed = ""
    if "hisseli" in blob:
        deed = "hisseli"
    elif re.search(r"mustakil|musatkil|tek tapu|tek parsel", blob):
        deed = "mustakil"
    zoning = ""
    if re.search(r"imarsiz|imar yok|imar disi|tarla vasf|zirai vasf", blob):
        zoning = "imarsiz"
    elif re.search(r"sanayi imarli|sanayi imar|sanayi arsa|organize sanayi", blob):
        zoning = "sanayi"
    elif re.search(r"ticari imarli|ticari imar|ticari arsa|ticari\+konut", blob):
        zoning = "ticari"
    elif re.search(r"imarli|konut imar|villa imar|\bimar\b|kat karsiligi", blob):
        zoning = "imarli"
    return zoning, deed


def _classify_fsbo_source(row: Dict[str, Any]) -> str:
    """fsbo_leads kaydını 4 kaynağa ayırır: 'bank' | 'builder' | 'agency' | 'fsbo'."""
    stype = tr_norm(str(row.get("seller_type") or ""))
    title_n = tr_norm(str(row.get("title") or ""))
    if "banka" in stype or "bankasindan" in title_n or "bankasi'ndan" in title_n or "bankadan" in title_n:
        return "bank"
    if any(k in stype for k in ("insaat", "muteahhit")):
        return "builder"
    st = str(row.get("status") or "").lower()
    if st == "emlak_ofisi" or any(k in stype for k in ("emlak", "ofis", "firma", "magaza", "turizm")):
        return "agency"
    return "fsbo"


_BENCH_CACHE: Dict[Tuple[Any, ...], Tuple[float, Dict[Tuple[str, ...], Tuple[int, ...]]]] = {}
_STALE_BENCH_CACHE: Dict[Tuple[Any, ...], Tuple[float, Dict[Tuple[str, ...], Tuple[int, ...]]]] = {}
_BENCH_TTL_SEC = 300.0
_MARKET_ROWS_CACHE: Dict[Tuple[Any, ...], Tuple[float, List[Dict[str, Any]]]] = {}
_DATE_PARSE_CACHE: Dict[str, Any] = {}


def invalidate_market_cache() -> None:
    """Yeni ilan ekleme/güncelleme sonrası bellek içi emsal ve endeks önbelleğini temizler."""
    _MARKET_ROWS_CACHE.clear()
    _BENCH_CACHE.clear()
    _STALE_BENCH_CACHE.clear()


def _fast_age_days(pdate: str, today_date: Any) -> int:
    if not pdate or len(pdate) < 10:
        return 0
    key = pdate[:10]
    dt = _DATE_PARSE_CACHE.get(key)
    if dt is None:
        try:
            from datetime import date as _date

            dt = _date.fromisoformat(key)
        except ValueError:
            dt = False
        if len(_DATE_PARSE_CACHE) > 2048:
            _DATE_PARSE_CACHE.clear()
        _DATE_PARSE_CACHE[key] = dt
    if not dt:
        return 0
    return max(0, (today_date - dt).days)


def _db_market_sig(conn: Any) -> Tuple[Any, ...]:
    cnt_p = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(id),0), COALESCE(MAX(price_updated_at),'') FROM properties"
    ).fetchone()
    cnt_f = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(id),0), COALESCE(MAX(price_updated_at),'') FROM fsbo_leads"
    ).fetchone()
    return (cnt_p[0], cnt_p[1], cnt_p[2], cnt_f[0], cnt_f[1], cnt_f[2])


def _collect_market_rows(
    db_obj: Any,
    sqm_mode: str = "auto",
    days: int = 0,
    source_filter: str = "all",
    need_hooks: bool = True,
) -> List[Dict[str, Any]]:
    cutoff_iso = (
        (datetime.now() - timedelta(days=int(days))).isoformat(timespec="seconds")
        if int(days or 0) > 0
        else ""
    )
    src_f = str(source_filter or "all").strip().lower()
    with db_obj.connect() as conn:
        sig = _db_market_sig(conn)
        ckey = (str(getattr(db_obj, "db_path", "")), sqm_mode, bool(need_hooks), sig)
        now_t = time.monotonic()
        cached = _MARKET_ROWS_CACHE.get(ckey)
        if cached and (now_t - cached[0]) < _BENCH_TTL_SEC:
            base_rows = cached[1]
        else:
            prop_rows = conn.execute(
                """
                SELECT id, code, listing_type, property_type, neighborhood, title, rooms,
                       area_sqm, gross_sqm, net_sqm, price, building_age, features,
                       description, zoning_status, builder_name, portal_url,
                       lat, lng, created_at, price_updated_at
                FROM properties
                WHERE status != 'pasif' AND price > 0
                """
            ).fetchall()
            fsbo_rows = conn.execute(
                """
                SELECT id, title, owner_name, seller_type, status, district, neighborhood,
                       neighborhood_std, property_type, price, gross_sqm, net_sqm,
                       listing_url, specs_text, description, building_age, in_site,
                       builder_name, lat, lng, created_at, price_updated_at
                FROM fsbo_leads
                WHERE status != 'yayinda_degil' AND price > 0
                """
            ).fetchall()
            base_rows = []
            for r in prop_rows:
                d = dict(r)
                price_ts = str(d.get("price_updated_at") or d.get("created_at") or "").strip()
                pt = normalize_property_type(str(d.get("property_type") or "Daire"))
                sqm, sqm_kind = extract_sqm_info(d, sqm_mode, pt=pt)
                if sqm < 15:
                    continue
                lt = normalize_listing_type(str(d.get("listing_type") or ""), int(d.get("price") or 0)) or "satilik"
                pps = float(d["price"]) / float(sqm)
                if not _valid_pps(pps, lt, pt):
                    continue
                nb = normalize_neighborhood(str(d.get("neighborhood") or ""))
                zoning, deed = _land_flags(d, pt)
                if need_hooks:
                    hmeta = extract_listing_hooks(d)
                else:
                    hmeta = {"in_site": False, "builder_name": str(d.get("builder_name") or ""), "hooks": [], "keys": set()}
                base_rows.append(
                    {
                        "id": int(d["id"]),
                        "source": "portfolio",
                        "title": d.get("title") or d.get("code") or "",
                        "neighborhood": nb,
                        "property_type": pt,
                        "listing_type": lt,
                        "rooms": _extract_rooms_from_row(d),
                        "price": int(d["price"]),
                        "price_ts": price_ts,
                        "price_date": price_ts[:10],
                        "sqm": sqm,
                        "sqm_kind": sqm_kind,
                        "net_sqm": int(d.get("net_sqm") or 0),
                        "gross_sqm": int(d.get("gross_sqm") or 0),
                        "pps": round(pps),
                        "age_bucket": _extract_age_from_row(d),
                        "age_fine": _extract_age_fine_from_row(d),
                        "land_zoning": zoning,
                        "land_deed": deed,
                        "in_site": hmeta["in_site"],
                        "builder_name": hmeta["builder_name"],
                        "hooks": hmeta["hooks"],
                        "hook_keys": hmeta["keys"],
                        "lat": float(d.get("lat") or 0),
                        "lng": float(d.get("lng") or 0),
                        "url": str(d.get("portal_url") or ""),
                    }
                )

            for r in fsbo_rows:
                d = dict(r)
                row_src = _classify_fsbo_source(d)
                price_ts = str(d.get("price_updated_at") or d.get("created_at") or "").strip()
                pt = normalize_property_type(str(d.get("property_type") or "Daire"))
                sqm, sqm_kind = extract_sqm_info(d, sqm_mode, pt=pt)
                if sqm < 15:
                    continue
                blob = f"{d.get('listing_url') or ''} {d.get('title') or ''} {d.get('specs_text') or ''}"
                lt = normalize_listing_type(blob, int(d.get("price") or 0)) or "satilik"
                pps = float(d["price"]) / float(sqm)
                if not _valid_pps(pps, lt, pt):
                    continue
                nb = normalize_neighborhood(str(d.get("neighborhood_std") or d.get("neighborhood") or ""))
                if not nb and d.get("district"):
                    parts = [p.strip() for p in str(d["district"]).split("/") if p.strip()]
                    if len(parts) >= 3:
                        nb = normalize_neighborhood(parts[-1])
                zoning, deed = _land_flags(d, pt)
                if need_hooks:
                    hmeta = extract_listing_hooks(d)
                else:
                    hmeta = {
                        "in_site": int(d.get("in_site") or 0) == 1,
                        "builder_name": str(d.get("builder_name") or ""),
                        "hooks": [],
                        "keys": set(),
                    }
                base_rows.append(
                    {
                        "id": int(d["id"]),
                        "source": row_src,
                        "title": d.get("title") or d.get("owner_name") or ("Ofis İlanı" if row_src == "agency" else "FSBO"),
                        "neighborhood": nb,
                        "property_type": pt,
                        "listing_type": lt,
                        "rooms": _extract_rooms_from_row(d),
                        "price": int(d["price"]),
                        "price_ts": price_ts,
                        "price_date": price_ts[:10],
                        "sqm": sqm,
                        "sqm_kind": sqm_kind,
                        "net_sqm": int(d.get("net_sqm") or 0),
                        "gross_sqm": int(d.get("gross_sqm") or 0),
                        "pps": round(pps),
                        "age_bucket": _extract_age_from_row(d),
                        "age_fine": _extract_age_fine_from_row(d),
                        "land_zoning": zoning,
                        "land_deed": deed,
                        "in_site": hmeta["in_site"],
                        "builder_name": hmeta["builder_name"],
                        "hooks": hmeta["hooks"],
                        "hook_keys": hmeta["keys"],
                        "lat": float(d.get("lat") or 0),
                        "lng": float(d.get("lng") or 0),
                        "url": str(d.get("listing_url") or ""),
                    }
                )
            if len(_MARKET_ROWS_CACHE) > 8:
                _MARKET_ROWS_CACHE.clear()
            _MARKET_ROWS_CACHE[ckey] = (now_t, base_rows)

    if not cutoff_iso and src_f in ("", "all"):
        return base_rows
    return [
        row
        for row in base_rows
        if (src_f in ("", "all") or row["source"] == src_f)
        and (not cutoff_iso or not row["price_ts"] or row["price_ts"] >= cutoff_iso)
    ]


def build_market_benchmarks(
    db_obj: Any, sqm_mode: str = "net", days: int = 90, max_stale_sec: float = 0.0
) -> Dict[Tuple[str, ...], Tuple[int, int, int, int]]:
    """
    Her (listing_type, property_type, neighborhood, age) ve genel (listing_type, property_type, neighborhood)
    kümesi için (medyan_tl_m2, örneklem_sayısı, p25_tl_m2, p75_tl_m2) haritası üretir (300sn önbellekli).
    """
    now_t = time.monotonic()
    skey = (str(getattr(db_obj, "db_path", "")), sqm_mode, int(days))
    if max_stale_sec > 0.0:
        stale_hit = _STALE_BENCH_CACHE.get(skey)
        if stale_hit and (now_t - stale_hit[0]) < max_stale_sec:
            return stale_hit[1]

    with db_obj.connect() as conn:
        sig = _db_market_sig(conn)
    ckey = (str(getattr(db_obj, "db_path", "")), sqm_mode, int(days), sig)
    hit = _BENCH_CACHE.get(ckey)
    if hit and (now_t - hit[0]) < _BENCH_TTL_SEC:
        _STALE_BENCH_CACHE[skey] = hit
        return hit[1]

    rows = _collect_market_rows(db_obj, sqm_mode=sqm_mode, days=days, need_hooks=False)
    if not rows and days > 0:
        rows = _collect_market_rows(db_obj, sqm_mode=sqm_mode, days=0, need_hooks=False)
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
        if row.get("age_fine") and row["age_fine"] != row["age_bucket"]:
            buckets.setdefault((lt, pt, nb, row["age_fine"]), []).append(row["pps"])
    res: Dict[Tuple[str, ...], Tuple[int, int, int, int]] = {}
    for k, vals in buckets.items():
        if not vals:
            continue
        sv = sorted(vals)
        res[k] = (
            _percentile(sv, 0.50),
            len(sv),
            _percentile(sv, 0.25),
            _percentile(sv, 0.75),
        )
    if len(_BENCH_CACHE) > 24:
        _BENCH_CACHE.clear()
    _BENCH_CACHE[ckey] = (now_t, res)
    if len(_STALE_BENCH_CACHE) > 24:
        _STALE_BENCH_CACHE.clear()
    _STALE_BENCH_CACHE[skey] = (now_t, res)
    return res


def evaluate_item_vs_market(
    item: Dict[str, Any],
    benchmarks: Dict[Tuple[str, ...], Tuple[int, ...]],
    sqm_mode: str = "net",
) -> Optional[Dict[str, Any]]:
    """Tek bir FSBO veya Portföy kaydını bulunduğu bölge (+ yaş segmenti) medyan m² değeriyle kıyaslar ve TL tahmini bandı döner."""
    price = int(item.get("price") or 0)
    pt = normalize_property_type(str(item.get("property_type") or "Daire"))
    sqm, sqm_kind = extract_sqm_info(item, sqm_mode, pt=pt)
    if price <= 0 or sqm < 15:
        return None
    blob = f"{item.get('listing_type') or ''} {item.get('listing_url') or item.get('url') or ''} {item.get('title') or ''}"
    lt = normalize_listing_type(blob, price) or "satilik"
    pps = float(price) / float(sqm)
    if not _valid_pps(pps, lt, pt):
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
    age_f = _extract_age_fine_from_row(item)
    age_b = _extract_age_from_row(item)

    bench = None
    bench_label = nb
    if age_f and (lt, pt, nb, age_f) in benchmarks and benchmarks[(lt, pt, nb, age_f)][1] >= 2:
        bench = benchmarks[(lt, pt, nb, age_f)]
        bench_label = f"{nb} • {AGE_BUCKET_LABELS.get(age_f, age_f)}"
    elif age_b and (lt, pt, nb, age_b) in benchmarks and benchmarks[(lt, pt, nb, age_b)][1] >= 2:
        bench = benchmarks[(lt, pt, nb, age_b)]
        bench_label = f"{nb} • {AGE_BUCKET_LABELS.get(age_b, age_b)}"
    elif (lt, pt, nb) in benchmarks and benchmarks[(lt, pt, nb)][1] >= 2:
        bench = benchmarks[(lt, pt, nb)]
    if not bench:
        return None

    bench_med = int(bench[0])
    cnt = int(bench[1])
    bench_p25 = int(bench[2]) if len(bench) >= 4 else int(round(bench_med * 0.90))
    bench_p75 = int(bench[3]) if len(bench) >= 4 else int(round(bench_med * 1.10))
    if bench_med <= 0:
        return None
    delta_pct = round(((pps - bench_med) / bench_med) * 100.0)
    band = "deal" if delta_pct <= -12 else ("high" if delta_pct >= 15 else "fair")

    def _rnd(v: float) -> int:
        if lt in ("kiralik", "gunluk_kiralik"):
            return int(round(v / 500.0) * 500)
        return int(round(v / 10_000.0) * 10_000)

    return {
        "price_per_sqm": int(round(pps)),
        "bench_median_m2": bench_med,
        "sqm_kind": sqm_kind,
        "delta_pct": int(delta_pct),
        "band": band,
        "bench_label": bench_label,
        "sample_count": cnt,
        "est_value_low": _rnd(bench_p25 * sqm),
        "est_value_mid": _rnd(bench_med * sqm),
        "est_value_high": _rnd(bench_p75 * sqm),
    }


def refresh_single_fsbo_valuation(db_obj: Any, fsbo_id: int) -> bool:
    """Tek bir FSBO kaydının tahmini değer kolonlarını önbellekli benchmark ile hesaplayıp DB'ye yazar."""
    try:
        with db_obj.connect() as conn:
            row = conn.execute("SELECT * FROM fsbo_leads WHERE id = ?", (int(fsbo_id),)).fetchone()
            if not row:
                return False
            d = dict(row)
        bench = build_market_benchmarks(db_obj, max_stale_sec=300.0)
        ev = evaluate_item_vs_market(d, bench)
        now = datetime.now().isoformat(timespec="seconds")
        with db_obj.connect() as conn:
            if ev:
                lbl = f"{ev['bench_label']} (n={ev['sample_count']})"
                conn.execute(
                    """
                    UPDATE fsbo_leads
                    SET est_value_low = ?, est_value_mid = ?, est_value_high = ?,
                        est_delta_pct = ?, est_bench_label = ?, est_updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        int(ev["est_value_low"]),
                        int(ev["est_value_mid"]),
                        int(ev["est_value_high"]),
                        int(ev["delta_pct"]),
                        lbl,
                        now,
                        int(fsbo_id),
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE fsbo_leads
                    SET est_value_low = 0, est_value_mid = 0, est_value_high = 0,
                        est_delta_pct = 0, est_bench_label = '', est_updated_at = ?
                    WHERE id = ?
                    """,
                    (now, int(fsbo_id)),
                )
        return True
    except Exception:
        return False


def refresh_fsbo_valuations_for_ids(db_obj: Any, fsbo_ids: List[int]) -> int:
    """Verilen FSBO ID listesinin tahmini değer kolonlarını tek benchmark + tek transaction ile günceller."""
    clean_ids = sorted({int(x) for x in fsbo_ids if int(x or 0) > 0})
    if not clean_ids:
        return 0
    bench = build_market_benchmarks(db_obj, max_stale_sec=300.0)
    now = datetime.now().isoformat(timespec="seconds")
    updated = 0
    placeholders = ",".join("?" for _ in clean_ids)
    with db_obj.connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM fsbo_leads WHERE id IN ({placeholders}) AND price > 0",
            clean_ids,
        ).fetchall()
        for r in rows:
            d = dict(r)
            ev = evaluate_item_vs_market(d, bench)
            if ev:
                lbl = f"{ev['bench_label']} (n={ev['sample_count']})"
                conn.execute(
                    """
                    UPDATE fsbo_leads
                    SET est_value_low = ?, est_value_mid = ?, est_value_high = ?,
                        est_delta_pct = ?, est_bench_label = ?, est_updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        int(ev["est_value_low"]),
                        int(ev["est_value_mid"]),
                        int(ev["est_value_high"]),
                        int(ev["delta_pct"]),
                        lbl,
                        now,
                        int(d["id"]),
                    ),
                )
                updated += 1
    return updated


def refresh_all_fsbo_valuations(db_obj: Any) -> int:
    """Tüm açık FSBO kayıtlarının tahmini değer kolonlarını tek seferde topluca günceller (haftalık görev)."""
    _BENCH_CACHE.clear()
    bench = build_market_benchmarks(db_obj)
    now = datetime.now().isoformat(timespec="seconds")
    updated = 0
    with db_obj.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM fsbo_leads WHERE status NOT IN ('yayinda_degil', 'portfoye_donustu') AND price > 0"
        ).fetchall()
        for r in rows:
            d = dict(r)
            ev = evaluate_item_vs_market(d, bench)
            if ev:
                lbl = f"{ev['bench_label']} (n={ev['sample_count']})"
                conn.execute(
                    """
                    UPDATE fsbo_leads
                    SET est_value_low = ?, est_value_mid = ?, est_value_high = ?,
                        est_delta_pct = ?, est_bench_label = ?, est_updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        int(ev["est_value_low"]),
                        int(ev["est_value_mid"]),
                        int(ev["est_value_high"]),
                        int(ev["delta_pct"]),
                        lbl,
                        now,
                        int(d["id"]),
                    ),
                )
                updated += 1
    return updated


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


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    """İki GPS koordinatı arasındaki kuş uçuşu mesafeyi metre cinsinden hesaplar."""
    r = 6_371_000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return int(round(2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))))


def _percentile(sorted_vals: List[int], q: float) -> int:
    if not sorted_vals:
        return 0
    if len(sorted_vals) == 1:
        return int(sorted_vals[0])
    pos = (len(sorted_vals) - 1) * max(0.0, min(1.0, q))
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return int(sorted_vals[lo])
    frac = pos - lo
    return int(round(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac))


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
