from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Optional

BUDGET_FLEXIBILITY = 0.15

_TR_MAP = str.maketrans({
    "İ": "I", "ı": "i", "Ş": "S", "ş": "s",
    "Ğ": "G", "ğ": "g", "Ü": "U", "ü": "u",
    "Ö": "O", "ö": "o", "Ç": "C", "ç": "c",
})

_SUFFIX_RE = re.compile(
    r"(?:^|\s)(?:mahallesi|mah\.?|mh\.?|koyu|köyü|beldesi|bld\.?|bulvari|blv\.?)(?=\s|$|[.,])",
    re.IGNORECASE,
)

NEIGHBORHOOD_ALIASES = {
    "alipasa": "Alipaşa",
    "ali pasa": "Alipaşa",
    "inkoy": "İnköy",
    "in koy": "İnköy",
    "inkoyu": "İnköy",
    "100 yil": "100. Yıl",
    "yuzuncu yil": "100. Yıl",
    "30 agustos": "30 Ağustos",
    "otuz agustos": "30 Ağustos",
    "75 yil": "75. Yıl",
    "yetmisbesinci yil": "75. Yıl",
    "organize sanayi": "Organize Sanayi",
    "organizesanayi": "Organize Sanayi",
    "organize sanayi bolgesi": "Organize Sanayi",
    "osb": "Organize Sanayi",
    "dumlupinar": "Dumlupınar",
    "bolucek": "Bölücek",
    "bolcek": "Bölücek",
    "yunusemre": "Yunusemre",
    "yunus emre": "Yunusemre",
    "gaybiefendi": "Gaybiefendi",
    "gaybi efendi": "Gaybiefendi",
    "zafertepe": "Zafertepe",
    "akkent": "Akkent",
    "meydan": "Meydan",
    "yildirim beyazit": "Yıldırım Beyazıt",
    "yildirim bayezid": "Yıldırım Beyazıt",
    "cumhuriyet": "Cumhuriyet",
    "fatih": "Fatih",
    "yenidogan": "Yenidoğan",
    "evliya celebi": "Evliya Çelebi",
    "balikli": "Balıklı",
    "servi": "Servi",
    "ziraat": "Ziraat",
    "parmakoren": "Parmakören",
    "enne": "Enne",
    "bozcahoyuk": "Bozcahöyük",
    "bahcelievler": "Bahçelievler",
    "fuatpasa": "Fuatpaşa",
    "fuat pasa": "Fuatpaşa",
    "laleli": "Laleli",
    "mecidiye": "Mecidiye",
    "pirler": "Pirler",
    "saray": "Saray",
    "sultaniye": "Sultaniye",
    "cedit": "Cedit",
    "okcu": "Okçu",
    "agackoy": "Ağaçköy",
    "seyitomer": "Seyitömer",
    "yoncali": "Yoncalı",
    "calca": "Çalca",
    "alayunt": "Alayunt",
    "vefa": "Vefa",
    "hamidiye": "Hamidiye",
    "maltepe": "Maltepe",
    "osmangazi": "Osmangazi",
    "sultanbagi": "Sultanbağı",
    "ikizuyuk": "İkizüyük",
    "ok meydani": "Okmeydanı",
    "okmeydani": "Okmeydanı",
    "hilalkent": "Hilalkent",
    "sporkent": "Sporkent",
    "gazi kemal": "Gazi Kemal",
    "g kemal": "Gazi Kemal",
    "gazikemal": "Gazi Kemal",
    "kirazpinar": "Kirazpınar",
    "lala huseyin pasa": "Lala Hüseyin Paşa",
    "lalahuseyinpasa": "Lala Hüseyin Paşa",
    "l huseyin pasa": "Lala Hüseyin Paşa",
    "istiklal": "İstiklal",
    "perli": "Perli",
    "cemalettin": "Cemalettin",
    "siner": "Siner",
    "mehmet akif ersoy": "Mehmet Akif Ersoy",
    "m akif ersoy": "Mehmet Akif Ersoy",
    "haciazizler": "Hacıazizler",
    "haci azizler": "Hacıazizler",
    "cogurler": "Çöğürler",
    "atakent": "Atakent",
    "aydogdu": "Aydoğdu",
    "borekciler": "Börekçiler",
    "camlica": "Çamlıca",
    "geven": "Geven",
    "gultepe": "Gültepe",
    "kelemyenice": "Kelemyenice",
    "kopruoren": "Köprüören",
    "maruf": "Maruf",
    "samanpazari": "Samanpazarı",
    "sofu": "Sofu",
    "ilica": "Ilıca",
    "andiz": "Andız",
    "guvecci": "Güveçci",
    "kirgilli": "Kırgıllı",
}

_PROPERTY_TYPE_RULES = [
    ("Çiftlik Evi", ("ciftlik evi", "ciftlik-evi")),
    ("Köşk & Konak", ("kosk", "kosk & konak", "kosk-konak")),
    ("Yalı", ("yali dairesi", "yali-dairesi", "yali")),
    ("Prefabrik Ev", ("prefabrik",)),
    ("Villa", ("villa",)),
    ("Yazlık", ("yazlik",)),
    ("Müstakil Ev", ("mustakil ev", "mustakil-ev", "mustakil", "koy evi")),
    ("Rezidans", ("rezidans", "residence")),
    ("Bungalov", ("bungalov", "bungalow", "tiny house")),
    ("Kooperatif", ("kooperatif",)),
    ("Devre Mülk", ("devre mulk", "devre-mulk", "devremulk")),
    ("Turistik Tesis", ("turistik tesis", "turistik-tesis", "butik otel", "apart otel", "tatil koyu", "pansiyon", "otel")),
    ("Bina", ("komple bina", "komple-bina", "satilik bina", "kiralik bina", "emlak-bina")),
    ("Fabrika & Atölye", ("fabrika", "imalathane", "atolye", "uretim tesisi")),
    ("Zeytinlik", ("zeytinlik",)),
    ("Bağ & Bahçe", ("bag & bahce", "bag bahce", "hobi bahcesi", "bag-bahce")),
    ("Tarla", ("tarla",)),
    ("Arsa", ("arsa", "imarli arsa", "arazi")),
    ("Dükkan & Mağaza", ("dukkan", "magaza", "bufe", "kafe", "restoran", "lokanta")),
    ("Depo", ("depo", "antrepo", "soguk hava")),
    ("İş Yeri", ("is yeri", "is-yeri", "isyeri", "ofis", "buro", "plaza", "is hani")),
    ("Daire", ("daire", "konut")),
]

PROPERTY_CATEGORY_GROUPS = {
    "konut": {
        "Daire", "Rezidans", "Villa", "Müstakil Ev", "Yazlık",
        "Bungalov", "Prefabrik Ev", "Çiftlik Evi", "Köşk & Konak", "Yalı", "Kooperatif",
    },
    "is_yeri": {"Dükkan & Mağaza", "İş Yeri", "Fabrika & Atölye", "Depo"},
    "arsa": {"Arsa", "Tarla", "Bağ & Bahçe", "Zeytinlik"},
    "bina": {"Bina"},
    "turistik_tesis": {"Turistik Tesis"},
    "devre_mulk": {"Devre Mülk"},
}

_ROOMS_ALIASES = {
    "studio": "1+0",
    "studyo": "1+0",
    "1+0": "1+0",
    "0+1": "1+0",
}


def tr_norm(text: str) -> str:
    """Türkçe karakterleri ASCII küçük harfe dönüştürür."""
    t = (text or "").translate(_TR_MAP)
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return t.lower().strip()


def _token_fuzzy_match(norm_candidate: str, canonical_set: set[str]) -> Optional[str]:
    cand_tokens = set(norm_candidate.split())
    if not cand_tokens:
        return None
    scored = []
    for canonical in canonical_set:
        canon_tokens = set(tr_norm(canonical).replace(".", " ").split())
        if not canon_tokens:
            continue
        overlap = len(cand_tokens & canon_tokens)
        score = overlap / max(len(cand_tokens), len(canon_tokens))
        if score >= 0.8:
            scored.append((score, canonical))
    scored.sort(reverse=True)
    return scored[0][1] if len(scored) == 1 else None


def normalize_neighborhood(raw: str) -> str:
    """Ham mahalle adını 4 katmanlı (norm -> sonek -> alias -> fuzzy) standart iç formata çevirir."""
    val = (raw or "").strip()
    if not val:
        return ""
    norm = _SUFFIX_RE.sub(" ", tr_norm(val)).replace(".", " ")
    norm = re.sub(r"\s+", " ", norm).strip(" .,-/")
    if norm in NEIGHBORHOOD_ALIASES:
        return NEIGHBORHOOD_ALIASES[norm]
    fuzzy = _token_fuzzy_match(norm, set(NEIGHBORHOOD_ALIASES.values()))
    if fuzzy:
        return fuzzy
    cleaned = _SUFFIX_RE.sub(" ", val)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,-/")
    return cleaned or val


def parse_location_text(location_text: str) -> dict[str, str]:
    """'Kütahya / Merkez / Alipaşa Mah.' veya 2 parçalı 'Merkez / Alipaşa Mah.' metnini ayrıştırır."""
    parts = [p.strip() for p in (location_text or "").split("/") if p.strip()]
    if len(parts) >= 3:
        return {
            "city": parts[0],
            "district": parts[1],
            "neighborhood": normalize_neighborhood(parts[-1]),
        }
    if len(parts) == 2:
        p0_n = tr_norm(parts[0])
        p1_n = tr_norm(parts[1])
        p1_clean = _SUFFIX_RE.sub(" ", p1_n).replace(".", " ").strip()
        # "Merkez / Alipaşa Mah." veya "Alipaşa / Dumlupınar Mh." gibi il adı olmadan gelen 2 parçalı konum
        if (
            p0_n == "merkez"
            or re.search(r"\b(?:mah|mh|koy|koyu|bld|beldesi)\b", p1_n)
            or p1_clean in NEIGHBORHOOD_ALIASES
        ):
            return {
                "city": "Kütahya",
                "district": "Merkez" if p0_n != "merkez" else parts[0],
                "neighborhood": normalize_neighborhood(parts[1]),
            }
        return {"city": parts[0], "district": parts[1], "neighborhood": ""}
    if len(parts) == 1:
        p0_n = tr_norm(parts[0])
        p0_clean = _SUFFIX_RE.sub(" ", p0_n).replace(".", " ").strip()
        if re.search(r"\b(?:mah|mh|koy|koyu|bld|beldesi)\b", p0_n) or p0_clean in NEIGHBORHOOD_ALIASES:
            return {"city": "Kütahya", "district": "Merkez", "neighborhood": normalize_neighborhood(parts[0])}
        return {"city": parts[0], "district": "", "neighborhood": ""}
    return {"city": "", "district": "", "neighborhood": ""}


def normalize_listing_type(raw_or_blob: str, price: int = 0) -> str:
    norm = tr_norm(raw_or_blob).replace("_", " ").replace("-", " ")
    if "devren" in norm:
        if "kiralik" in norm:
            return "devren_kiralik"
        return "devren_satilik"
    if "kat karsiligi" in norm:
        return "kat_karsiligi"
    if "gunluk kiralik" in norm or "turistik gunluk" in norm or "sezonluk kiralik" in norm:
        return "gunluk_kiralik"
    if "kiralik" in norm:
        return "kiralik"
    if "satilik" in norm:
        return "satilik"
    if price > 0:
        return "kiralik" if price < 150_000 else "satilik"
    return ""


def normalize_property_type(raw_or_blob: str, default: str = "Daire") -> str:
    norm = tr_norm(raw_or_blob)
    if not norm:
        return default
    # 0. Tam kanonik tip adı eşleşmesi (ör. 'Bina' -> 'Bina', 'Daire'ye düşmesin!)
    for canonical, _ in _PROPERTY_TYPE_RULES:
        if norm == tr_norm(canonical):
            return canonical
    # 1. URL kategori önceliği: Sahibinden ana kategori yolundan kesin tip ayrımı
    if "/ilan/emlak-turistik-tesis-" in norm or "/emlak-turistik-tesis" in norm:
        return "Turistik Tesis"
    if "/ilan/emlak-bina-" in norm or "/satilik-bina" in norm or "/kiralik-bina" in norm:
        return "Bina"
    if "/ilan/emlak-devre-mulk-" in norm or "/devre-mulk" in norm:
        return "Devre Mülk"
    if "/ilan/emlak-arsa-" in norm or "/satilik-arsa" in norm or "/kiralik-arsa" in norm or "/kat-karsiligi-satilik-arsa" in norm:
        if "zeytinlik" in norm:
            return "Zeytinlik"
        if any(k in norm for k in ("bag & bahce", "bag bahce", "hobi bahce", "bag-bahce")):
            return "Bağ & Bahçe"
        if "tarla" in norm:
            return "Tarla"
        return "Arsa"
    if "/ilan/emlak-is-yeri-" in norm or "-is-yeri-" in norm:
        if any(k in norm for k in ("fabrika", "imalathane", "atolye", "uretim-tesisi")):
            return "Fabrika & Atölye"
        if any(k in norm for k in ("komple-bina", "komple bina")):
            return "Bina"
        if any(k in norm for k in ("depo", "antrepo", "soguk-hava")):
            return "Depo"
        if any(k in norm for k in ("dukkan", "magaza", "bufe", "kafe", "restoran", "lokanta")):
            return "Dükkan & Mağaza"
        return "İş Yeri"

    # 2. Serbest metin / Konut: yanıltıcı kelimeleri temizle (emlak ofisi, bina yaşı, bahçe katı, bahçelievler, konakları)
    cleaned = re.sub(
        r"\b(?:emlak|gayrimenkul|yatirim)\s+ofis\w*|\bbina\s+yas\w*|\bbahcelievler\w*|\bbahce\s+kat\w*|\b\w*konaklar\w*|\b\w*binada\b",
        " ",
        norm,
    )

    def _has_kw(text: str, kw: str) -> bool:
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text))

    if "/ilan/emlak-konut-" in norm:
        # Konut URL'sinde ticari/arsa kuralları tetiklenmesin
        for canonical, keywords in _PROPERTY_TYPE_RULES:
            if canonical in (
                "Çiftlik Evi",
                "Köşk & Konak",
                "Yalı",
                "Prefabrik Ev",
                "Villa",
                "Yazlık",
                "Müstakil Ev",
                "Rezidans",
                "Bungalov",
                "Kooperatif",
                "Devre Mülk",
            ):
                if any(_has_kw(cleaned, kw) for kw in keywords):
                    return canonical
        return "Daire"

    for canonical, keywords in _PROPERTY_TYPE_RULES:
        if any(_has_kw(cleaned, kw) for kw in keywords):
            return canonical
    return default


def normalize_rooms(raw: str) -> str:
    txt = (raw or "").strip()
    if not txt:
        return ""
    norm = tr_norm(txt)
    if norm in _ROOMS_ALIASES:
        return _ROOMS_ALIASES[norm]
    if "5 ve uzeri" in norm or "5+" in norm:
        return "5+"
    m = re.search(r"(\d+)\s*\+\s*(\d+)", norm)
    if m:
        return f"{m.group(1)}+{m.group(2)}"
    return txt


def budget_ok(listing_price: int, max_budget: int, flexibility: float = BUDGET_FLEXIBILITY) -> bool:
    if max_budget <= 0 or listing_price <= 0:
        return True
    return listing_price <= int(max_budget * (1.0 + flexibility))


def parse_sqm_range(raw: Any) -> tuple[int, int]:
    """'100-150', '100+', 'en az 90', 'maks 160', '0'/'farketmez' metnini (min_sqm, max_sqm) olarak ayrıştırır."""
    txt = tr_norm(str(raw or "")).replace("–", "-").replace("—", "-")
    txt = re.sub(r"\b(?:m2|m²|net|brut|metrekare)\b", " ", txt).strip()
    if not txt or txt in ("0", "-", "farketmez", "egal", "beliebig", "any", "yok", "sinirsiz"):
        return 0, 0
    m_rng = re.search(r"(\d+)\s*-\s*(\d+)", txt)
    if m_rng:
        lo, hi = int(m_rng.group(1)), int(m_rng.group(2))
        if lo > hi > 0:
            lo, hi = hi, lo
        return max(0, lo), max(0, hi)
    m_only_hi = re.search(r"(?:^-\s*(\d+)|(?:max|maks|en\s*fazla|<=|<)\s*(\d+))", txt)
    if m_only_hi:
        hi = int(m_only_hi.group(1) or m_only_hi.group(2))
        return 0, max(0, hi)
    m_num = re.search(r"(\d+)", txt)
    if m_num:
        return max(0, int(m_num.group(1))), 0
    return 0, 0


def format_sqm_range(min_sqm: int = 0, max_sqm: int = 0, sqm_mode: str = "net", lang: str = "tr") -> str:
    lo = int(min_sqm or 0)
    hi = int(max_sqm or 0)
    if lo <= 0 and hi <= 0:
        return ""
    mode_lbl = ("Brüt" if lang == "tr" else "Brutto") if str(sqm_mode or "net").lower() == "gross" else "Net"
    if lo > 0 and hi > 0:
        return f"{lo}–{hi} m² {mode_lbl}"
    if lo > 0:
        return f"{lo}+ m² {mode_lbl}"
    return f"≤ {hi} m² {mode_lbl}"


def rooms_match(prop_rooms: str, req_rooms: str) -> bool:
    r_req = normalize_rooms(req_rooms)
    if not r_req or tr_norm(r_req) == "farketmez":
        return True
    r_prop = normalize_rooms(prop_rooms)
    if not r_prop:
        return False
    if r_req == "5+":
        m = re.match(r"(\d+)\+", r_prop)
        return bool(m and int(m.group(1)) >= 5)
    return r_req == r_prop


_BAD_PHOTO_TOKENS = (
    "assets/images/",
    "iconhas",
    "no-image",
    "spacer",
    "blank:",
    "logo",
    "favicon",
    ".svg",
)


def is_valid_listing_photo(url: str) -> bool:
    u = str(url or "").strip()
    if not u.startswith("http"):
        return False
    low = u.lower()
    return not any(tok in low for tok in _BAD_PHOTO_TOKENS)


def upgrade_listing_photo_url(url: str) -> str:
    u = str(url or "").strip()
    if not is_valid_listing_photo(u):
        return ""
    u = re.sub(r"/(?:s_thmb_|lthmb_|m_thmb_|thmb_)", "/x5_", u)
    u = u.replace("_thmb.", ".")
    if u.lower().endswith(".avif"):
        u = u[:-5] + ".jpg"
    return u


def _parse_photo_list(raw_urls: Any) -> list[str]:
    if isinstance(raw_urls, str):
        try:
            raw_urls = json.loads(raw_urls)
        except Exception:
            return []
    if not isinstance(raw_urls, (list, tuple)):
        return []
    return [str(u).strip() for u in raw_urls if str(u).strip()]


def clean_listing_photo_urls(raw_urls: Any, fallback_url: str = "", limit: int = 10) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for candidate in [*_parse_photo_list(raw_urls), fallback_url]:
        up = upgrade_listing_photo_url(candidate)
        if up and up not in seen:
            seen.add(up)
            out.append(up)
            if len(out) >= limit:
                break
    return out


def is_low_quality_photo_url(url: str) -> bool:
    low = str(url or "").strip().lower()
    if not low or any(tok in low for tok in _BAD_PHOTO_TOKENS):
        return True
    return any(t in low for t in ("/s_thmb_", "/lthmb_", "/m_thmb_", "/thmb_"))


def photos_should_upgrade(old_raw_urls: Any, new_raw_urls: Any, old_cover: str = "", new_cover: str = "") -> bool:
    clean_new = clean_listing_photo_urls(new_raw_urls, new_cover)
    if not clean_new:
        return False
    old_raw_list = _parse_photo_list(old_raw_urls)
    if old_cover and not old_raw_list:
        old_raw_list = [old_cover]
    clean_old = clean_listing_photo_urls(old_raw_list, old_cover)
    if not clean_old:
        return True
    if any(is_low_quality_photo_url(u) for u in old_raw_list):
        return True
    if len(clean_new) > len(clean_old):
        return True
    return len(clean_new) >= len(clean_old) and clean_new != clean_old


def get_fsbo_missing_bits(row: dict[str, Any]) -> list[str]:
    """Bir FSBO kaydında detay sayfasından tamamlanması gereken eksik alanları döndürür."""
    missing: list[str] = []
    if not str(row.get("phone") or row.get("advertiser_phone") or "").strip():
        missing.append("Tel")
    photos = clean_listing_photo_urls(
        row.get("photo_urls_json") or row.get("photo_urls") or [],
        str(row.get("photo_url") or ""),
    )
    raw_cover = str(row.get("photo_url") or "").strip()
    if not photos or is_low_quality_photo_url(raw_cover):
        missing.append("Foto")
    pt_norm = normalize_property_type(
        str(row.get("property_type") or "") + " " + str(row.get("title") or "") + " " + str(row.get("listing_url") or "")
    )
    is_land = pt_norm in PROPERTY_CATEGORY_GROUPS["arsa"]
    if is_land:
        has_land_meta = any(
            str(row.get(k) or "").strip()
            for k in ("zoning_status", "deed_status", "ada_no", "parsel_no", "kaks_emsal")
        )
        if not has_land_meta and not str(row.get("description") or "").strip():
            missing.append("İmar/Tapu")
    elif not int(row.get("net_sqm") or 0) and not str(row.get("advertiser_name") or "").strip():
        missing.append("Detay")
    try:
        lat = float(row.get("lat") or 0)
        lng = float(row.get("lng") or 0)
    except (TypeError, ValueError):
        lat, lng = 0.0, 0.0
    has_gps = 35.0 <= lat <= 43.0 and 25.0 <= lng <= 46.0
    has_desc = bool(str(row.get("description") or "").strip())
    if not has_gps and not has_desc:
        missing.append("Konum/Detay")
    return missing
