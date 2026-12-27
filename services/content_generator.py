from __future__ import annotations

import re
from typing import Any, Dict

from config import settings
from services.formatting import format_price, listing_label


def _slug_tag(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    cleaned = text.translate(tr_map)
    cleaned = re.sub(r"[^a-zA-Z0-9]", "", cleaned)
    return cleaned.lower()


def _badge_for_lang(listing_type: str, lang: str) -> str:
    lt = (listing_type or "satilik").lower()
    return listing_label(lt, lang if lang in ("tr", "de", "en") else "tr")


def generate_social_pack(prop: Dict[str, Any], lang: str = "tr") -> Dict[str, str]:
    use_lang = lang if lang in ("tr", "de", "en") else "tr"
    badge = _badge_for_lang(prop["listing_type"], use_lang)
    price_str = format_price(prop["price"], prop.get("currency", "TL"))
    district = prop.get("district", "")
    neighborhood = prop.get("neighborhood", "")
    city = prop.get("city") or settings.office_city
    location = ", ".join(p for p in [neighborhood, district, city] if p)
    rooms = prop.get("rooms", "")
    gross_m2 = int(prop.get("gross_sqm") or 0)
    net_m2 = int(prop.get("net_sqm") or 0)
    if gross_m2 and net_m2:
        if use_lang == "de":
            area = f"Brutto {gross_m2} m² / Netto {net_m2} m²"
        elif use_lang == "en":
            area = f"Gross {gross_m2} m² / Net {net_m2} m²"
        else:
            area = f"Brüt {gross_m2} m² / Net {net_m2} m²"
    elif gross_m2 or net_m2:
        area = f"{net_m2 or gross_m2} m²"
    else:
        area = f"{prop['area_sqm']} m²" if prop.get("area_sqm") else ""
    floor = prop.get("floor", "")
    features_raw = prop.get("features", "")
    feature_list = [f.strip() for f in features_raw.split(",") if f.strip()]
    prop_type = prop.get("property_type", "Daire")

    # 1. Instagram Post / Reels Açıklaması (başlık, açıklama ve özellikler olduğu gibi korunur)
    loc_head = (district or city).upper()
    if use_lang == "de":
        ig_head = f"✨ NEUES {badge}-ANGEBOT IN {loc_head}! ✨"
        lbl_rooms, lbl_area, lbl_floor = "Zimmer", "Fläche", "Etage"
        cta_ig = "📩 Für Details & Besichtigungstermin senden Sie uns eine DM oder rufen Sie an."
        lbl_code, lbl_auth, lbl_eids, lbl_link = (
            "Objekt-Code",
            "Gewerbeerlaubnis-Nr.",
            "EİDS-Code",
            "Verifizierter Inseratslink",
        )
        base_tags = ["#immobilien", "#realestate", f"#{_slug_tag(badge)}", "#investment", "#neueszuhause"]
        lbl_wa_cta = f"Für weitere Informationen & Besichtigung: {settings.office_name}"
        portal_intro = f"Präsentiert von {settings.office_name} — {badge}: {prop_type} in {location}."
        portal_feat_head = "HIGHLIGHTS & MERKMALE:"
        lbl_p_code, lbl_p_price, lbl_p_desc = "Objekt-Code", "Preis", "BESCHREIBUNG:"
        portal_cta = "Kontaktieren Sie uns gerne für ausführliche Informationen und einen Besichtigungstermin."
    elif use_lang == "en":
        ig_head = f"✨ NEW {badge} LISTING IN {loc_head}! ✨"
        lbl_rooms, lbl_area, lbl_floor = "Rooms", "Area", "Floor"
        cta_ig = "📩 DM or call us for details and an on-site viewing appointment."
        lbl_code, lbl_auth, lbl_eids, lbl_link = (
            "Property Code",
            "License No",
            "EIDS Code",
            "Verified Listing URL",
        )
        base_tags = ["#realestate", "#property", f"#{_slug_tag(badge)}", "#investment", "#dreamhome"]
        lbl_wa_cta = f"For details and viewing appointment: {settings.office_name}"
        portal_intro = f"Offered by {settings.office_name} — {badge} {prop_type} located in {location}."
        portal_feat_head = "KEY FEATURES:"
        lbl_p_code, lbl_p_price, lbl_p_desc = "Listing Code", "Price", "DESCRIPTION:"
        portal_cta = "Please contact us for detailed information and to arrange a viewing."
    else:
        ig_head = f"✨ {loc_head}'DE YENİ {badge} FIRSATI! ✨"
        lbl_rooms, lbl_area, lbl_floor = "Oda Sayısı", "Alan", "Kat"
        cta_ig = "📩 Detaylı bilgi ve yerinde sunum için DM veya telefonla ulaşabilirsiniz."
        lbl_code, lbl_auth, lbl_eids, lbl_link = (
            "Portföy Kodu",
            "Yetki Belgesi No",
            "EİDS Kodu",
            "Doğrulanmış İlan Linki",
        )
        base_tags = ["#emlak", "#gayrimenkul", f"#{_slug_tag(badge)}", "#yatırım", "#yeniyuva"]
        lbl_wa_cta = f"Detaylı bilgi ve randevu için: {settings.office_name}"
        portal_intro = (
            f"{settings.office_name} güvencesiyle sunulan bu {badge.lower()} {prop_type.lower()}, "
            f"{location} konumunda yer almaktadır."
        )
        portal_feat_head = "ÖNE ÇIKAN ÖZELLİKLER:"
        lbl_p_code, lbl_p_price, lbl_p_desc = "İlan Kodu", "Fiyat", "AÇIKLAMA:"
        portal_cta = "Detaylı bilgi ve yer gösterimi için bizimle iletişime geçebilirsiniz."

    ig_lines = [
        ig_head,
        "",
        f"🏡 {prop['title']}",
        f"📍 {location}",
        f"💰 {price_str}",
        "",
    ]
    if rooms:
        ig_lines.append(f"▪️ {lbl_rooms}: {rooms}")
    if area:
        ig_lines.append(f"▪️ {lbl_area}: {area}")
    if floor:
        ig_lines.append(f"▪️ {lbl_floor}: {floor}")
    if prop.get("building_age"):
        lbl_age = "Alter" if use_lang == "de" else ("Building Age" if use_lang == "en" else "Bina Yaşı")
        ig_lines.append(f"▪️ {lbl_age}: {prop['building_age']}")
    if prop.get("heating"):
        lbl_heat = "Heizung" if use_lang == "de" else ("Heating" if use_lang == "en" else "Isıtma")
        ig_lines.append(f"▪️ {lbl_heat}: {prop['heating']}")
    dues_val = int(prop.get("dues") or 0)
    if dues_val > 0:
        lbl_dues = "Hausgeld" if use_lang == "de" else ("Dues" if use_lang == "en" else "Aidat")
        ig_lines.append(f"▪️ {lbl_dues}: {format_price(dues_val, prop.get('currency', 'TL'))}")
    ada_no = str(prop.get("ada_no") or "").strip()
    parsel_no = str(prop.get("parsel_no") or "").strip()
    if ada_no or parsel_no:
        ig_lines.append(f"▪️ Ada / Parsel: {ada_no or '-'} / {parsel_no or '-'}")
    if prop.get("zoning_status"):
        lbl_zon = "Widmung" if use_lang == "de" else ("Zoning" if use_lang == "en" else "İmar Durumu")
        ig_lines.append(f"▪️ {lbl_zon}: {prop['zoning_status']}")
    for feat in feature_list[:6]:
        ig_lines.append(f"▪️ {feat}")

    if prop.get("description"):
        ig_lines.extend(["", prop["description"]])

    ig_lines.extend(["", cta_ig, f"🏢 {settings.office_name}"])
    if settings.office_phone:
        ig_lines.append(f"📞 {settings.office_phone}")
    if settings.office_instagram:
        ig_lines.append(f"📲 {settings.office_instagram}")
    ig_lines.append(f"🔖 {lbl_code}: {prop['code']}")
    if settings.office_auth_no:
        ig_lines.append(f"🏛 {lbl_auth}: {settings.office_auth_no}")
    if prop.get("eids_code"):
        ig_lines.append(f"🛡 {lbl_eids}: {prop['eids_code']}")
    if prop.get("portal_url"):
        ig_lines.append(f"🔗 {lbl_link}: {prop['portal_url']}")

    tags = list(base_tags[:3])
    if district:
        tags.append(f"#{_slug_tag(district)}")
        tags.append(f"#{_slug_tag(district)}emlak")
    if city:
        tags.append(f"#{_slug_tag(city)}emlak")
    if prop_type:
        tags.append(f"#{_slug_tag(prop_type)}")
    tags.extend(base_tags[3:])
    ig_lines.extend(["", " ".join(dict.fromkeys(t for t in tags if len(t) > 1))])

    # 2. WhatsApp Müşteri Paylaşım Metni (Mal sahibi bilgisi kesinlikle yok)
    wa_lines = [
        f"*{badge} {prop_type.upper()} | {prop['code']}*",
        f"📌 *{prop['title']}*",
        f"📍 {location}",
        f"💰 *{price_str}*",
    ]
    spec_line = " | ".join(p for p in [rooms, area, floor] if p)
    if spec_line:
        wa_lines.append(f"📐 {spec_line}")
    if feature_list:
        wa_lines.append(f"✨ {', '.join(feature_list)}")
    if prop.get("description"):
        wa_lines.append(f"\n{prop['description']}")
    wa_lines.append(f"\n{lbl_wa_cta}")
    if settings.office_phone:
        wa_lines.append(f"📞 {settings.office_phone}")
    if settings.office_auth_no:
        wa_lines.append(f"🏛 {lbl_auth}: {settings.office_auth_no}")
    if prop.get("eids_code"):
        wa_lines.append(f"🛡 {lbl_eids}: {prop['eids_code']}")
    if prop.get("portal_url"):
        wa_lines.append(f"🔗 {lbl_link}: {prop['portal_url']}")

    # 3. İlan Sitesi (Sahibinden / Hepsiemlak) Metni
    portal_lines = [
        f"{prop['title'].upper()} - {location.upper()}",
        "",
        portal_intro,
        "",
        portal_feat_head,
        f"- {lbl_p_code}: {prop['code']}",
        f"- {lbl_p_price}: {price_str}",
    ]
    if rooms:
        portal_lines.append(f"- {lbl_rooms}: {rooms}")
    if area:
        portal_lines.append(f"- {lbl_area}: {area}")
    if floor:
        portal_lines.append(f"- {lbl_floor}: {floor}")
    for feat in feature_list:
        portal_lines.append(f"- {feat}")

    if prop.get("description"):
        portal_lines.extend(["", lbl_p_desc, prop["description"]])

    portal_footer = f"{settings.office_name} | {settings.office_phone}" if settings.office_phone else settings.office_name
    portal_lines.extend(["", portal_cta, portal_footer])
    if settings.office_auth_no:
        portal_lines.append(f"🏛 {lbl_auth}: {settings.office_auth_no}")

    has_eids = bool((prop.get("eids_code") or "").strip() or (prop.get("portal_url") or "").strip())
    return {
        "instagram": "\n".join(ig_lines),
        "whatsapp": "\n".join(wa_lines),
        "portal": "\n".join(portal_lines),
        "eids_warning": "" if has_eids else "1",
        "lang": use_lang,
    }
