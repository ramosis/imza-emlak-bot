from __future__ import annotations

from datetime import datetime, timedelta
from typing import Dict

FSBO_STATUS_LABELS: Dict[str, str] = {
    "yeni": "🆕 İncelenmemiş",
    "ulasilamadi": "📵 Ulaşılamadı",
    "tekrar_ara": "🔁 Tekrar Aranacak",
    "gorusuldu": "✅ Görüşüldü",
    "olumsuz": "🚫 Olumsuz (Kendim Satacağım)",
    "eski_musteri": "🗂 Eski Müşteri / Beklemede",
    "randevu": "📅 Randevu Alındı",
    "emlak_ofisi": "🏢 Emlak Ofisi Arşivi",
    "yayinda_degil": "🔴 İlan Yayından Kalktı",
    "portfoye_donustu": "✅ Portföye Dönüştü",
}

FSBO_STATUS_LABELS_DE: Dict[str, str] = {
    "yeni": "🆕 Ungeprüft",
    "ulasilamadi": "📵 Nicht erreicht",
    "tekrar_ara": "🔁 Wiedervorlage",
    "gorusuldu": "✅ Kontaktiert",
    "olumsuz": "🚫 Abgelehnt (Selbstverkauf)",
    "eski_musteri": "🗂 Bestandskunde / Wartend",
    "randevu": "📅 Termin vereinbart",
    "emlak_ofisi": "🏢 Maklerbüro-Archiv",
    "yayinda_degil": "🔴 Inserat offline",
    "portfoye_donustu": "✅ In Bestand übernommen",
}


def fsbo_status_label(status: str, lang: str = "tr") -> str:
    table = FSBO_STATUS_LABELS_DE if lang == "de" else FSBO_STATUS_LABELS
    return table.get(status, status)

OBJECTION_CARDS: Dict[str, str] = {
    "no_agency": (
        "💬 <b>İTİRAZ: \"Emlakçıyla çalışmıyorum\"</b>\n\n"
        "<i>\"Çok haklısınız, bugüne kadar kötü deneyimler yaşamış olabilirsiniz. "
        "Ben zaten sizi telefonda sözleşmeye ikna etmek için aramadım; bölgedeki güncel satış "
        "fiyatlarını ve hazır alıcı profilimizi paylaşmak için 5 dakikalık bir kahve içmek isterim. "
        "Mülkünüzü kendiniz satmaya devam ederken, sadece cebinizdeki net rakamı koruyacak alıcım "
        "çıkarsa haber vereyim, uygun mu?\"</i>"
    ),
    "commission": (
        "💬 <b>İTİRAZ: \"Komisyon vermek istemiyorum\"</b>\n\n"
        "<i>\"Sizi çok iyi anlıyorum, amacınız elinize en yüksek net rakamın geçmesi. "
        "Sahibinden ilanlarda alıcılar zaten 'emlakçı yok' diye %5–10 daha sert pazarlık yapıyor. "
        "Biz profesyonel fotoğraf, Reels tanıtımı ve nitelikli alıcı elemesiyle mülkünüzü değerinde "
        "satıp elinize geçecek net rakamı koruyoruz. Gelin 10 dakikada bölge emsallerine birlikte bakalım.\"</i>"
    ),
    "try_myself": (
        "💬 <b>İTİRAZ: \"Önce kendim deneyeceğim\"</b>\n\n"
        "<i>\"Harika, umarım en kısa sürede gönlünüzce satarsınız! "
        "İsterseniz numaranızı kaydedeyim; 3–4 hafta içinde istediğiniz sonucu alamazsanız "
        "bir kahve içip pazarlama planı konuşalım. Bu arada dairenizi merak eden ciddi bir alıcım "
        "olursa sizi arayabilir miyim?\"</i>"
    ),
    "expiring": (
        "💬 <b>25. GÜN / İLAN SÜRESİ DOLARKEN ARAMA:</b>\n\n"
        "<i>\"Merhaba [İsim] Bey/Hanım, İmza GYO'dan [Danışman]. Geçen ay konuşmuştuk, "
        "ilanınızın süresi dolmak üzere olduğunu gördüm — satış gerçekleşti mi, yoksa hâlâ güncel mi? "
        "Son 1 ayda bölgede benzer mülkler için ciddi alıcı talepleri birikti. "
        "Yarın 10 dakika uğrayıp profesyonel çekim ve güncel fiyat stratejisini konuşalım mı?\"</i>"
    ),
}


def reminder_iso_from_days(days: int) -> str:
    if days <= 0:
        return ""
    target = datetime.now() + timedelta(days=days)
    return target.replace(hour=10, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
