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


def generate_social_pack(prop: Dict[str, Any], lang: str = "tr") -> Dict[str, str]:
    badge = listing_label(prop["listing_type"], lang)
    price_str = format_price(prop["price"], prop.get("currency", "TL"))
    district = prop.get("district", "")
    neighborhood = prop.get("neighborhood", "")
    city = prop.get("city") or settings.office_city
    location = ", ".join(p for p in [neighborhood, district, city] if p)
    rooms = prop.get("rooms", "")
    gross_m2 = int(prop.get("gross_sqm") or 0)
    net_m2 = int(prop.get("net_sqm") or 0)
    if gross_m2 and net_m2:
        area = f"Brüt {gross_m2} m² / Net {net_m2} m²"
    elif gross_m2 or net_m2:
        area = f"{net_m2 or gross_m2} m²"
    else:
        area = f"{prop['area_sqm']} m²" if prop.get("area_sqm") else ""
    floor = prop.get("floor", "")
    features_raw = prop.get("features", "")
    feature_list = [f.strip() for f in features_raw.split(",") if f.strip()]

    # 1. Instagram Post / Reels Açıklaması
    ig_lines = [
        f"✨ {district.upper() or city.upper()}'DE YENİ {badge} FIRSATI! ✨",
        "",
        f"🏡 {prop['title']}",
        f"📍 {location}",
        f"💰 {price_str}",
        "",
    ]
    if rooms:
        ig_lines.append(f"▪️ Oda Sayısı: {rooms}")
    if area:
        ig_lines.append(f"▪️ Alan: {area}")
    if floor:
        ig_lines.append(f"▪️ Kat: {floor}")
    for feat in feature_list[:6]:
        ig_lines.append(f"▪️ {feat}")

    if prop.get("description"):
        ig_lines.extend(["", prop["description"]])

    ig_lines.extend(
        [
            "",
            f"📩 Detaylı bilgi ve yerinde sunum için DM veya telefonla ulaşabilirsiniz.",
            f"🏢 {settings.office_name}",
        ]
    )
    if settings.office_phone:
        ig_lines.append(f"📞 {settings.office_phone}")
    if settings.office_instagram:
        ig_lines.append(f"📲 {settings.office_instagram}")
    ig_lines.append(f"🔖 Portföy Kodu: {prop['code']}")
    if settings.office_auth_no:
        ig_lines.append(f"🏛 Yetki Belgesi No: {settings.office_auth_no}")
    if prop.get("eids_code"):
        ig_lines.append(f"🛡 EİDS Kodu: {prop['eids_code']}")
    if prop.get("portal_url"):
        ig_lines.append(f"🔗 Doğrulanmış İlan Linki: {prop['portal_url']}")

    tags = ["#emlak", "#gayrimenkul", f"#{_slug_tag(badge)}"]
    if district:
        tags.append(f"#{_slug_tag(district)}")
        tags.append(f"#{_slug_tag(district)}emlak")
    if city:
        tags.append(f"#{_slug_tag(city)}emlak")
    if prop.get("property_type"):
        tags.append(f"#{_slug_tag(prop['property_type'])}")
    tags.extend(["#yatırım", "#yeniyuva"])
    ig_lines.extend(["", " ".join(dict.fromkeys(t for t in tags if len(t) > 1))])

    # 2. WhatsApp Müşteri Paylaşım Metni (Mal sahibi bilgisi kesinlikle yok)
    wa_lines = [
        f"*{badge} {prop.get('property_type', 'Daire').upper()} | {prop['code']}*",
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
    wa_lines.append(f"\nDetaylı bilgi ve randevu için: {settings.office_name}")
    if settings.office_phone:
        wa_lines.append(f"📞 {settings.office_phone}")
    if settings.office_auth_no:
        wa_lines.append(f"🏛 Yetki Belgesi No: {settings.office_auth_no}")
    if prop.get("eids_code"):
        wa_lines.append(f"🛡 EİDS Kodu: {prop['eids_code']}")
    if prop.get("portal_url"):
        wa_lines.append(f"🔗 Doğrulanmış İlan Linki: {prop['portal_url']}")

    # 3. İlan Sitesi (Sahibinden / Hepsiemlak) Metni
    portal_lines = [
        f"{prop['title'].upper()} - {location.upper()}",
        "",
        f"{settings.office_name} güvencesiyle sunulan bu {badge.lower()} {prop.get('property_type', 'mülk').lower()}, "
        f"{location} konumunda yer almaktadır.",
        "",
        "ÖNE ÇIKAN ÖZELLİKLER:",
        f"- İlan Kodu: {prop['code']}",
        f"- Fiyat: {price_str}",
    ]
    if rooms:
        portal_lines.append(f"- Oda Sayısı: {rooms}")
    if area:
        portal_lines.append(f"- Alan: {area}")
    if floor:
        portal_lines.append(f"- Kat Bilgisi: {floor}")
    for feat in feature_list:
        portal_lines.append(f"- {feat}")

    if prop.get("description"):
        portal_lines.extend(["", "AÇIKLAMA:", prop["description"]])

    portal_footer = f"{settings.office_name} | {settings.office_phone}" if settings.office_phone else settings.office_name
    portal_lines.extend(
        [
            "",
            "Detaylı bilgi ve yer gösterimi için bizimle iletişime geçebilirsiniz.",
            portal_footer,
        ]
    )
    if settings.office_auth_no:
        portal_lines.append(f"🏛 Yetki Belgesi No: {settings.office_auth_no}")

    has_eids = bool((prop.get("eids_code") or "").strip() or (prop.get("portal_url") or "").strip())
    return {
        "instagram": "\n".join(ig_lines),
        "whatsapp": "\n".join(wa_lines),
        "portal": "\n".join(portal_lines),
        "eids_warning": "" if has_eids else "1",
    }
