"""
Kütahya Merkez Önemli Yerler (POI) Derleyici:
OpenStreetMap Overpass (+ opsiyonel Google Places API (New)) -> assets/kutahya_pois.json.gz

Kullanım:
    python scripts/build_pois.py
    python scripts/build_pois.py --with-google   # .env içindeki GOOGLE_PLACES_API_KEY ile eksikleri tamamlar
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

BBOX = (39.350, 29.780, 39.605, 30.140)  # min_lat, min_lng, max_lat, max_lng
OUT_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "kutahya_pois.json.gz")

POI_CATEGORIES: Dict[str, Dict[str, str]] = {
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

_GOOGLE_TILE_CENTERS: List[Tuple[float, float, float]] = [
    (39.424, 29.985, 1600.0),  # Merkez / Alipaşa / Servi / Yıldırım Beyazıt / Gaybiefendi
    (39.412, 29.972, 1600.0),  # Bahçelievler / Cumhuriyet / Dumlupınar / Fatih / Vefa
    (39.414, 30.005, 1600.0),  # Zafertepe / İstiklal / Yenidoğan / Maltepe
    (39.436, 29.965, 1600.0),  # Akkent / Bölücek
    (39.438, 30.008, 1600.0),  # Osmangazi / Meydan / Zığra
    (39.402, 29.948, 1600.0),  # Parmakören / İnköy
    (39.448, 30.056, 1600.0),  # Alayunt
    (39.495, 29.835, 1800.0),  # Yoncalı / Enne
    (39.388, 30.120, 1800.0),  # Organize Sanayi / Zafer OSB
    (39.480, 29.898, 2200.0),  # DPÜ Evliya Çelebi Yerleşkesi
]

_GOOGLE_TYPE_BATCHES: List[List[str]] = [
    ["school", "primary_school", "secondary_school", "preschool", "university", "mosque"],
    ["hospital", "doctor", "pharmacy"],
    ["police", "fire_station"],
    ["city_hall", "courthouse", "local_government_office", "post_office"],
    ["supermarket", "shopping_mall", "park", "bus_station", "train_station"],
]


def _dist_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    dy = (lat2 - lat1) * 111132.0
    dx = (lng2 - lng1) * 111132.0 * math.cos(math.radians(39.425))
    return math.hypot(dx, dy)


def _is_street_false_positive(name_lower: str) -> bool:
    return any(tok in name_lower for tok in ("sokak", "sokağı", "caddesi", "cad.", "bulvarı", "bulvar", " yolu"))


def classify_osm_tags(tags: Dict[str, Any]) -> Optional[str]:
    am = str(tags.get("amenity") or "").lower()
    bld = str(tags.get("building") or "").lower()
    hc = str(tags.get("healthcare") or "").lower()
    sh = str(tags.get("shop") or "").lower()
    ls = str(tags.get("leisure") or "").lower()
    hw = str(tags.get("highway") or "").lower()
    pt = str(tags.get("public_transport") or "").lower()
    rw = str(tags.get("railway") or "").lower()
    off = str(tags.get("office") or "").lower()
    nml = str(tags.get("name") or "").strip().lower()

    if am in ("police", "fire_station") or bld == "police" or any(k in nml for k in ("polis merkezi", "polis karakol", "karakol", "emniyet müdürlüğü", "emniyet amirliği", "jandarma", "itfaiye", "iftaiye", "polis nokta")):
        if not _is_street_false_positive(nml):
            return "guvenlik"
    if am in ("townhall", "courthouse", "post_office") or off == "government" or bld in ("government", "civic") or any(k in nml for k in ("valilik", "valiliği", "kaymakam", "belediye", "adliye", "adalet sarayı", "müdürlüğü", "sgk")):
        if not _is_street_false_positive(nml):
            return "kamu"
    if am == "pharmacy" or hc == "pharmacy":
        return "eczane"
    if am in ("hospital", "clinic", "doctors") or hc in ("hospital", "clinic", "centre", "doctor") or bld == "hospital" or any(k in nml for k in ("hastane", "aile sağlığı", "sağlık ocağı", "tıp merkezi")):
        if not _is_street_false_positive(nml):
            return "saglik"
    if am in ("school", "kindergarten", "college", "university") or bld in ("school", "kindergarten", "university") or any(k in nml for k in ("ilkokul", "ortaokul", "lise", "anaokulu", "kolej", "üniversite", "fakülte")):
        if not _is_street_false_positive(nml):
            return "okul"
    if am == "place_of_worship" or bld == "mosque" or any(k in nml for k in ("camii", "cami", "mescid", "mescit")):
        if not _is_street_false_positive(nml):
            return "cami"
    if sh in ("supermarket", "mall", "department_store") or am == "marketplace":
        return "market"
    if ls in ("park", "playground", "sports_centre", "stadium"):
        return "park"
    if hw == "bus_stop" or am == "bus_station" or pt in ("platform", "stop_position", "station") or rw in ("station", "halt"):
        return "ulasim"
    return None


def fetch_osm_pois(bbox: Tuple[float, float, float, float] = BBOX) -> List[Dict[str, Any]]:
    s, w, n, e = bbox
    query = f"""[out:json][timeout:60];
(
  nwr["amenity"~"^(school|kindergarten|college|university|hospital|clinic|doctors|pharmacy|place_of_worship|police|fire_station|townhall|courthouse|post_office|marketplace|bus_station|library|community_centre)$"]({s},{w},{n},{e});
  nwr["healthcare"]({s},{w},{n},{e});
  nwr["building"~"^(mosque|school|kindergarten|university|hospital|police|government|civic)$"]({s},{w},{n},{e});
  nwr["shop"~"^(supermarket|mall|department_store)$"]({s},{w},{n},{e});
  nwr["leisure"~"^(park|playground|sports_centre|stadium)$"]({s},{w},{n},{e});
  nwr["highway"="bus_stop"]({s},{w},{n},{e});
  nwr["public_transport"~"^(platform|stop_position|station)$"]({s},{w},{n},{e});
  nwr["railway"~"^(station|halt)$"]({s},{w},{n},{e});
  nwr["office"="government"]({s},{w},{n},{e});
  nwr["name"~"(Polis|Karakol|Emniyet|Jandarma|Aile Sağlığı|Sağlık Ocağı|Camii|Mescid|İlkokul|Ortaokul|Lise|Anaokulu)",i]({s},{w},{n},{e});
);
out center tags;"""
    req = urllib.request.Request(
        "https://overpass-api.de/api/interpreter",
        data=("data=" + urllib.parse.quote(query)).encode("utf-8"),
        headers={"User-Agent": "ImzaGYO-POIBuilder/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=75) as resp:
        raw = json.loads(resp.read().decode("utf-8"))

    out: List[Dict[str, Any]] = []
    seen_osm: set[Tuple[str, int]] = set()
    for el in raw.get("elements") or []:
        key = (str(el.get("type") or ""), int(el.get("id") or 0))
        if key in seen_osm:
            continue
        seen_osm.add(key)
        tags = el.get("tags") or {}
        cat = classify_osm_tags(tags)
        if not cat:
            continue
        lat = el.get("lat") if el.get("lat") is not None else (el.get("center") or {}).get("lat")
        lng = el.get("lon") if el.get("lon") is not None else (el.get("center") or {}).get("lon")
        if lat is None or lng is None:
            continue
        name = str(tags.get("name") or "").strip()
        if not name:
            name = POI_CATEGORIES[cat]["label"]
            named = False
        else:
            named = True
        out.append(
            {
                "id": f"osm:{key[0][0]}{key[1]}",
                "cat": cat,
                "name": name,
                "named": named,
                "lat": round(float(lat), 6),
                "lng": round(float(lng), 6),
                "src": "osm",
            }
        )
    return out


def _is_poi_false_positive(name_lower: str) -> bool:
    return any(
        tok in name_lower
        for tok in (
            "osgb",
            "ortak sağlık",
            "ortak saglik",
            "emeklileri",
            "tugay komutan",
            "atış poligonu",
            "atis poligonu",
        )
    )


def _classify_google_place(place: Dict[str, Any]) -> Optional[str]:
    types = {str(t).lower() for t in (place.get("types") or [])}
    pt = str(place.get("primaryType") or "").lower()
    dname = str((place.get("displayName") or {}).get("text") or "").strip().lower()
    if _is_poi_false_positive(dname):
        return None
    if pt:
        types.add(pt)
    if types & {"police", "fire_station"}:
        return "guvenlik"
    if types & {"city_hall", "courthouse", "local_government_office", "post_office"}:
        return "kamu"
    if "pharmacy" in types:
        return "eczane"
    if types & {"hospital", "doctor", "medical_clinic", "dental_clinic"}:
        return "saglik"
    if types & {"school", "primary_school", "secondary_school", "preschool", "university"}:
        return "okul"
    if "mosque" in types:
        return "cami"
    if types & {"supermarket", "shopping_mall", "grocery_store", "market"}:
        return "market"
    if types & {"park", "playground", "sports_complex", "stadium"}:
        return "park"
    if types & {"bus_station", "bus_stop", "train_station", "transit_station"}:
        return "ulasim"
    return None


def fetch_google_places_pois(api_key: str) -> List[Dict[str, Any]]:
    """
    Google Places API (New) Pro SKU ile (places.id, displayName, location, types, primaryType)
    Kütahya Merkez önemli noktalarını eksiksiz toplar.
    """
    if not api_key:
        return []
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": "places.id,places.displayName,places.location,places.types,places.primaryType",
    }
    collected: Dict[str, Dict[str, Any]] = {}

    for lat, lng, rad in _GOOGLE_TILE_CENTERS:
        for batch in _GOOGLE_TYPE_BATCHES:
            payload = {
                "includedTypes": batch,
                "maxResultCount": 20,
                "languageCode": "tr",
                "locationRestriction": {
                    "circle": {"center": {"latitude": lat, "longitude": lng}, "radius": rad}
                },
            }
            req = urllib.request.Request(
                "https://places.googleapis.com/v1/places:searchNearby",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                res = json.loads(resp.read().decode("utf-8"))
            for pl in res.get("places") or []:
                pid = str(pl.get("id") or "")
                cat = _classify_google_place(pl)
                loc = pl.get("location") or {}
                plat, plng = loc.get("latitude"), loc.get("longitude")
                dname = str((pl.get("displayName") or {}).get("text") or "").strip()
                if not pid or not cat or plat is None or plng is None or not dname:
                    continue
                collected[pid] = {
                    "id": f"gp:{pid}",
                    "cat": cat,
                    "name": dname,
                    "named": True,
                    "lat": round(float(plat), 6),
                    "lng": round(float(plng), 6),
                    "src": "google",
                }

    for text_q in (
        "Kütahya polis merkezi",
        "Kütahya ilçe emniyet müdürlüğü",
        "Kütahya aile sağlığı merkezi",
    ):
        payload = {
            "textQuery": text_q,
            "maxResultCount": 20,
            "languageCode": "tr",
            "locationBias": {
                "rectangle": {
                    "low": {"latitude": BBOX[0], "longitude": BBOX[1]},
                    "high": {"latitude": BBOX[2], "longitude": BBOX[3]},
                }
            },
        }
        req = urllib.request.Request(
            "https://places.googleapis.com/v1/places:searchText",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        for pl in res.get("places") or []:
            pid = str(pl.get("id") or "")
            cat = _classify_google_place(pl)
            if not cat and "polis" in text_q:
                cat = "guvenlik"
            elif not cat and "sağlığı" in text_q:
                cat = "saglik"
            loc = pl.get("location") or {}
            plat, plng = loc.get("latitude"), loc.get("longitude")
            dname = str((pl.get("displayName") or {}).get("text") or "").strip()
            if not pid or not cat or plat is None or plng is None or not dname:
                continue
            collected[pid] = {
                "id": f"gp:{pid}",
                "cat": cat,
                "name": dname,
                "named": True,
                "lat": round(float(plat), 6),
                "lng": round(float(plng), 6),
                "src": "google",
            }
    return list(collected.values())


def merge_and_dedup_pois(items: List[Dict[str, Any]], dedup_radius_m: float = 55.0) -> List[Dict[str, Any]]:
    # Google Places ve isimli kayıtlar öncelikli olacak şekilde sırala
    ordered = sorted(
        items,
        key=lambda x: (
            0 if x.get("src") == "google" else 1,
            0 if x.get("named") else 1,
            -len(str(x.get("name") or "")),
        ),
    )
    kept: List[Dict[str, Any]] = []
    for it in ordered:
        duplicate = False
        it_name = str(it.get("name") or "").lower()
        for ex in kept:
            if ex["cat"] != it["cat"]:
                continue
            if _dist_m(ex["lat"], ex["lng"], it["lat"], it["lng"]) <= dedup_radius_m:
                ex_name = str(ex.get("name") or "").lower()
                if (not it.get("named")) or (not ex.get("named")) or it_name == ex_name or it_name in ex_name or ex_name in it_name:
                    duplicate = True
                    break
        if not duplicate:
            kept.append(
                {
                    "id": it["id"],
                    "cat": it["cat"],
                    "name": it["name"],
                    "lat": it["lat"],
                    "lng": it["lng"],
                    "src": it["src"],
                }
            )
    kept.sort(key=lambda x: (x["cat"], x["name"]))
    return kept


def _read_google_key_from_env() -> str:
    key = os.getenv("GOOGLE_PLACES_API_KEY", "").strip()
    if key:
        return key
    env_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
    if os.path.exists(env_file):
        with open(env_file, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if s.startswith("GOOGLE_PLACES_API_KEY="):
                    return s.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--with-google", action="store_true", help="GOOGLE_PLACES_API_KEY ile eksik noktaları Google Places'tan çek")
    args = parser.parse_args()

    print("OpenStreetMap üzerinden Kütahya önemli yerleri indiriliyor...")
    all_items = fetch_osm_pois()
    sources = ["osm"]
    print(f"OSM adayı: {len(all_items)}")

    if args.with_google:
        gkey = _read_google_key_from_env()
        if not gkey:
            print("UYARI: GOOGLE_PLACES_API_KEY bulunamadı, yalnızca OSM ile devam ediliyor.")
        else:
            print("Google Places API (New) taraması çalıştırılıyor...")
            gp = fetch_google_places_pois(gkey)
            print(f"Google Places adayı: {len(gp)}")
            all_items.extend(gp)
            sources.append("google")

    merged = merge_and_dedup_pois(all_items)
    payload = {
        "version": 1,
        "bbox": list(BBOX),
        "sources": sources,
        "count": len(merged),
        "pois": merged,
    }
    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with gzip.open(OUT_PATH, "wt", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    size_kb = os.path.getsize(OUT_PATH) / 1024.0
    print(f"Hazır: {OUT_PATH} ({size_kb:.1f} KB) | Toplam POI: {len(merged)}")


if __name__ == "__main__":
    main()
