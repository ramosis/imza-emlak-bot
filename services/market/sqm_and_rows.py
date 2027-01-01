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
    deed_raw = tr_norm(str(row.get("deed_status") or ""))
    deed = ""
    if "hisseli" in deed_raw:
        deed = "hisseli"
    elif re.search(r"mustakil|musatkil|tek tapu|tek parsel", deed_raw):
        deed = "mustakil"
    zoning_raw = tr_norm(str(row.get("zoning_status") or ""))
    zoning = ""
    if zoning_raw and "belirtilmemis" not in zoning_raw:
        if re.search(r"imarsiz|imar yok|imar disi|tarla|bag|bahce|zeytin|zirai|sit alani|tarim", zoning_raw):
            zoning = "imarsiz"
        elif "sanayi" in zoning_raw or "depolama" in zoning_raw:
            zoning = "sanayi"
        elif "ticari" in zoning_raw or "turizm" in zoning_raw:
            zoning = "ticari"
        elif re.search(r"konut|villa|imarli|toplu konut|kat karsiligi|karma|ozel", zoning_raw):
            zoning = "imarli"
    if not deed or not zoning:
        blob = tr_norm(
            f"{row.get('title') or ''} {row.get('zoning_status') or ''} {row.get('deed_status') or ''} {row.get('description') or ''} {row.get('specs_text') or ''} {row.get('features') or ''}"
        )
        if not deed:
            if "hisseli" in blob:
                deed = "hisseli"
            elif re.search(r"mustakil|musatkil|tek tapu|tek parsel", blob):
                deed = "mustakil"
        if not zoning:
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
                       description, zoning_status, ada_no, parsel_no, builder_name, portal_url,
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
                       builder_name, zoning_status, kaks_emsal, gabari, deed_status,
                       ada_no, parsel_no, lat, lng, created_at, price_updated_at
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
                        "zoning_status": str(d.get("zoning_status") or ""),
                        "kaks_emsal": str(d.get("kaks_emsal") or ""),
                        "gabari": str(d.get("gabari") or ""),
                        "deed_status": str(d.get("deed_status") or ""),
                        "ada_no": str(d.get("ada_no") or ""),
                        "parsel_no": str(d.get("parsel_no") or ""),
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
                        "zoning_status": str(d.get("zoning_status") or ""),
                        "kaks_emsal": str(d.get("kaks_emsal") or ""),
                        "gabari": str(d.get("gabari") or ""),
                        "deed_status": str(d.get("deed_status") or ""),
                        "ada_no": str(d.get("ada_no") or ""),
                        "parsel_no": str(d.get("parsel_no") or ""),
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
