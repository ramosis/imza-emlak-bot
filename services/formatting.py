from __future__ import annotations

import re
from typing import Any, Dict

LISTING_LABELS = {
    "tr": {"satilik": "SATILIK", "kiralik": "KİRALIK"},
    "en": {"satilik": "FOR SALE", "kiralik": "FOR RENT"},
    "de": {"satilik": "ZU VERKAUFEN", "kiralik": "ZU VERMIETEN"},
}

STATUS_LABELS = {
    "aktif": "🟢 Aktif",
    "opsiyonlu": "🟡 Opsiyonlu",
    "satildi": "🔴 Satıldı / Kiralandı",
    "pasif": "⚪ Pasif",
}


def format_price(price: int, currency: str = "TL") -> str:
    if not price:
        return "Fiyat Sorunuz"
    formatted = f"{int(price):,}".replace(",", ".")
    return f"{formatted} {currency}"


def parse_price(text: str) -> int:
    cleaned = text.strip().lower().replace("tl", "").replace("₺", "").strip()
    multiplier = 1
    if "milyon" in cleaned or cleaned.endswith("m"):
        multiplier = 1_000_000
        cleaned = cleaned.replace("milyon", "").replace("m", "").strip()
    elif "bin" in cleaned or cleaned.endswith("k"):
        multiplier = 1_000
        cleaned = cleaned.replace("bin", "").replace("k", "").strip()

    cleaned = cleaned.replace(" ", "")
    if multiplier > 1:
        cleaned = cleaned.replace(",", ".")
        try:
            return int(float(cleaned) * multiplier)
        except ValueError:
            return 0

    digits = re.sub(r"[^\d]", "", cleaned)
    return int(digits) if digits else 0


def listing_label(listing_type: str, lang: str = "tr") -> str:
    return LISTING_LABELS.get(lang, LISTING_LABELS["tr"]).get(
        listing_type.lower(), listing_type.upper()
    )


def format_property_card(prop: Dict[str, Any], include_owner: bool = False) -> str:
    badge = listing_label(prop["listing_type"])
    status = STATUS_LABELS.get(prop.get("status", "aktif"), prop.get("status", ""))
    location = prop.get("district", "")
    if prop.get("neighborhood"):
        location = f"{location} / {prop['neighborhood']}"
    if prop.get("city"):
        location = f"{prop['city']} - {location}" if location else prop["city"]

    lines = [
        f"🏠 <b>{prop['code']} | {badge} {prop.get('property_type', 'Daire')}</b>",
        f"📌 <b>{prop['title']}</b>",
        f"📍 {location}",
        f"💰 <b>{format_price(prop['price'], prop.get('currency', 'TL'))}</b>",
    ]

    specs = []
    if prop.get("rooms"):
        specs.append(f"🛏 {prop['rooms']}")
    gross_m2 = int(prop.get("gross_sqm") or 0)
    net_m2 = int(prop.get("net_sqm") or 0)
    if gross_m2 or net_m2:
        m2_parts = []
        if gross_m2:
            m2_parts.append(f"Brüt {gross_m2} m²")
        if net_m2:
            m2_parts.append(f"Net {net_m2} m²")
        specs.append("📐 " + " / ".join(m2_parts))
    elif prop.get("area_sqm"):
        specs.append(f"📐 {prop['area_sqm']} m²")
    if prop.get("floor"):
        specs.append(f"🏢 {prop['floor']}")
    if specs:
        lines.append(" | ".join(specs))

    if prop.get("features"):
        lines.append(f"✨ Özellikler: {prop['features']}")
    if prop.get("description"):
        lines.append(f"📝 {prop['description']}")
    if prop.get("eids_code"):
        lines.append(f"🛡 EİDS / İlan No: {prop['eids_code']}")
    if prop.get("portal_url"):
        lines.append(f"🔗 Doğrulanmış İlan: {prop['portal_url']}")

    if include_owner:
        lines.append(f"\n📊 Durum: {status}")
        owner_parts = []
        if prop.get("owner_name"):
            owner_parts.append(prop["owner_name"])
        if prop.get("owner_phone"):
            owner_parts.append(prop["owner_phone"])
        if owner_parts:
            lines.append(f"🔒 <b>Mal Sahibi:</b> {' - '.join(owner_parts)}")
        if prop.get("owner_notes"):
            lines.append(f"🔒 <b>İç Not:</b> {prop['owner_notes']}")
        if prop.get("lat") and prop.get("lng"):
            lines.append(
                f"📍 <b>Konum Pin:</b> <a href=\"https://maps.google.com/?q={prop['lat']},{prop['lng']}\">Google Haritalar'da Aç</a>"
            )

    return "\n".join(lines)
