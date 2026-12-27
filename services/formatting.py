from __future__ import annotations

import re
from typing import Any, Dict

LISTING_LABELS = {
    "tr": {
        "satilik": "SATILIK",
        "kiralik": "KİRALIK",
        "gunluk_kiralik": "GÜNLÜK KİRALIK",
        "devren_satilik": "DEVREN SATILIK",
        "devren_kiralik": "DEVREN KİRALIK",
        "kat_karsiligi": "KAT KARŞILIĞI",
    },
    "en": {
        "satilik": "FOR SALE",
        "kiralik": "FOR RENT",
        "gunluk_kiralik": "DAILY RENTAL",
        "devren_satilik": "TRANSFER SALE",
        "devren_kiralik": "TRANSFER RENT",
        "kat_karsiligi": "FLAT FOR LAND",
    },
    "de": {
        "satilik": "ZU VERKAUFEN",
        "kiralik": "ZU VERMIETEN",
        "gunluk_kiralik": "TAGESMIETE",
        "devren_satilik": "ABLÖSE KAUF",
        "devren_kiralik": "ABLÖSE MIETE",
        "kat_karsiligi": "GEGEN WOHNUNG",
    },
}

STATUS_LABELS = {
    "aktif": "🟢 Aktif",
    "opsiyonlu": "🟡 Opsiyonlu",
    "satildi": "🔴 Satıldı / Kiralandı",
    "pasif": "⚪ Pasif",
}

STATUS_LABELS_DE = {
    "aktif": "🟢 Aktiv",
    "opsiyonlu": "🟡 Reserviert",
    "satildi": "🔴 Verkauft / Vermietet",
    "pasif": "⚪ Inaktiv",
}


def format_price(price: int, currency: str = "TL", lang: str = "tr") -> str:
    if not price:
        return "Preis auf Anfrage" if lang == "de" else "Fiyat Sorunuz"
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


def format_property_card(prop: Dict[str, Any], include_owner: bool = False, lang: str = "tr") -> str:
    badge = listing_label(prop["listing_type"], lang=lang)
    st_table = STATUS_LABELS_DE if lang == "de" else STATUS_LABELS
    status = st_table.get(prop.get("status", "aktif"), prop.get("status", ""))
    location = prop.get("district", "")
    if prop.get("neighborhood"):
        location = f"{location} / {prop['neighborhood']}"
    if prop.get("city"):
        location = f"{prop['city']} - {location}" if location else prop["city"]

    lines = [
        f"🏠 <b>{prop['code']} | {badge} {prop.get('property_type', 'Daire')}</b>",
        f"📌 <b>{prop['title']}</b>",
        f"📍 {location}",
        f"💰 <b>{format_price(prop['price'], prop.get('currency', 'TL'), lang=lang)}</b>",
    ]

    specs = []
    if prop.get("rooms"):
        specs.append(f"🛏 {prop['rooms']}")
    gross_m2 = int(prop.get("gross_sqm") or 0)
    net_m2 = int(prop.get("net_sqm") or 0)
    if gross_m2 or net_m2:
        m2_parts = []
        if gross_m2:
            brut_lbl = "Brutto" if lang == "de" else "Brüt"
            m2_parts.append(f"{brut_lbl} {gross_m2} m²")
        if net_m2:
            net_lbl = "Netto" if lang == "de" else "Net"
            m2_parts.append(f"{net_lbl} {net_m2} m²")
        specs.append("📐 " + " / ".join(m2_parts))
    elif prop.get("area_sqm"):
        specs.append(f"📐 {prop['area_sqm']} m²")
    if prop.get("floor"):
        specs.append(f"🏢 {prop['floor']}")
    if prop.get("building_age"):
        age_lbl = "Baujahr/Alter" if lang == "de" else "Bina Yaşı"
        specs.append(f"🏗 {age_lbl}: {prop['building_age']}")
    if prop.get("heating"):
        specs.append(f"🔥 {prop['heating']}")
    dues_val = int(prop.get("dues") or 0)
    if dues_val > 0:
        dues_lbl = "Hausgeld" if lang == "de" else "Aidat"
        specs.append(f"💳 {dues_lbl}: {format_price(dues_val, prop.get('currency', 'TL'), lang=lang)}")
    ada_no = str(prop.get("ada_no") or "").strip()
    parsel_no = str(prop.get("parsel_no") or "").strip()
    if ada_no or parsel_no:
        specs.append(f"🗺 Ada/Parsel: {ada_no or '-'}/{parsel_no or '-'}")
    if prop.get("zoning_status"):
        im_lbl = "Widmung" if lang == "de" else "İmar"
        specs.append(f"📜 {im_lbl}: {prop['zoning_status']}")
    if specs:
        lines.append(" | ".join(specs))

    if prop.get("features"):
        feat_lbl = "Ausstattung" if lang == "de" else "Özellikler"
        lines.append(f"✨ {feat_lbl}: {prop['features']}")
    if prop.get("description"):
        lines.append(f"📝 {prop['description']}")
    if prop.get("eids_code"):
        eids_lbl = "EİDS / Inserat-Nr." if lang == "de" else "EİDS / İlan No"
        lines.append(f"🛡 {eids_lbl}: {prop['eids_code']}")
    if prop.get("portal_url"):
        ver_lbl = "Verifiziertes Inserat" if lang == "de" else "Doğrulanmış İlan"
        lines.append(f"🔗 {ver_lbl}: {prop['portal_url']}")

    if include_owner:
        st_lbl = "Status" if lang == "de" else "Durum"
        lines.append(f"\n📊 {st_lbl}: {status}")
        owner_parts = []
        if prop.get("owner_name"):
            owner_parts.append(prop["owner_name"])
        if prop.get("owner_phone"):
            owner_parts.append(prop["owner_phone"])
        if owner_parts:
            own_lbl = "Eigentümer" if lang == "de" else "Mal Sahibi"
            lines.append(f"🔒 <b>{own_lbl}:</b> {' - '.join(owner_parts)}")
        if prop.get("owner_notes"):
            note_lbl = "Interne Notiz" if lang == "de" else "İç Not"
            lines.append(f"🔒 <b>{note_lbl}:</b> {prop['owner_notes']}")
        if prop.get("lat") and prop.get("lng"):
            pin_lbl = "Standort-Pin" if lang == "de" else "Konum Pin"
            maps_lbl = "In Google Maps öffnen" if lang == "de" else "Google Haritalar'da Aç"
            lines.append(
                f"📍 <b>{pin_lbl}:</b> <a href=\"https://maps.google.com/?q={prop['lat']},{prop['lng']}\">{maps_lbl}</a>"
            )

    return "\n".join(lines)
