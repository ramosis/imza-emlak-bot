"""Uygulama arayüzü yerelleştirme (TR / DE) yardımcıları.

Yalnızca bot ve Mini App arayüz butonları, başlıklar, alan etiketleri, yönlendirmeler
ve durum etiketleri çevrilir; portföy başlıkları, açıklamalar, özellikler, FSBO ilan
metinleri/notları ve müşteri/mal sahibi isimleri olduğu gibi bırakılır.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

SUPPORTED_LANGS = ("tr", "de")

BUTTON_DE: Dict[str, str] = {
    # Reply & Ana Menü butonları
    "🚀 Ofis Paneli (Mini App)": "🚀 Büro-Panel (Mini App)",
    "🚀 Mini App: FSBO Kartları": "🚀 Mini App: FSBO-Karten",
    "➕ Portföy Ekle": "➕ Objekt hinzufügen",
    "📋 Portföyler": "📋 Objekte",
    "📞 FSBO": "📞 FSBO",
    "📞 FSBO Arama": "📞 FSBO-Akquise",
    "📸 Foto Görevleri": "📸 Foto-Aufgaben",
    "🏠 Ana Menü": "🏠 Hauptmenü",
    "🔍 Portföy Ara": "🔍 Objektsuche",
    "🎯 Müşteri Talepleri": "🎯 Suchaufträge",
    "🤝 Satıcı Başvuruları": "🤝 Eigentümer-Anfragen",
    "🤝 Satıcı Başvurularını Gör": "🤝 Eigentümer-Anfragen",
    "📊 Ofis Özeti": "📊 Büro-Übersicht",
    "👥 Danışmanlar": "👥 Berater",
    "🧹 Sohbeti Temizle": "🧹 Chat leeren",
    "📝 Danışman Kaydı Oluştur": "📝 Berater-Registrierung",

    # Ortak navigasyon
    "⬅️ Ana Menü": "⬅️ Hauptmenü",
    "⬅️ Geri Dön": "⬅️ Zurück",
    "⬅️ Geri": "⬅️ Zurück",
    "◀️ Önceki": "◀️ Zurück",
    "⬅️ Önceki": "⬅️ Zurück",
    "Sonraki ▶️": "Weiter ▶️",
    "Sonraki ➡️": "Weiter ➡️",
    "❌ İptal Et": "❌ Abbrechen",
    "❌ İptal": "❌ Abbrechen",
    "❌ Vazgeç": "❌ Verwerfen",
    "❌ Reddet": "❌ Ablehnen",
    "🧹 Temizle": "🧹 Leeren",
    "🧹 Sıfırla": "🧹 Zurücksetzen",
    "⏭ Geç": "⏭ Überspringen",
    "✍️ Elle Yaz": "✍️ Manuell eingeben",
    "📋 Tümü": "📋 Alle",

    # Portföy aksiyonları & durumları
    "📝 Metinler": "📝 Texte",
    "📣 Yayın Kuyruğu": "📣 Publish-Queue",
    "🎨 Tasarım (Story/Post)": "🎨 Design (Story/Post)",
    "🎬 Reels Stüdyo": "🎬 Reels-Studio",
    "📦 Ham Arşiv": "📦 Roh-Archiv",
    "✨ Hazır Arşiv": "✨ Fertig-Archiv",
    "🖼 Medya Yönet": "🖼 Medien verwalten",
    "✏️ Düzenle": "✏️ Bearbeiten",
    "🎯 Eşleşenler": "🎯 Treffer",
    "🔄 Durum": "🔄 Status",
    "🔄 Durumu Kontrol Et": "🔄 Status prüfen",
    "🗑 Portföyü Sil": "🗑 Objekt löschen",
    "🗑 Silme Talebi": "🗑 Löschantrag",
    "⬅️ Portföye Dön": "⬅️ Zurück zum Objekt",
    "⬅️ Portföy Kartına Dön": "⬅️ Zurück zur Objektkarte",
    "⬅️ Ofis Özeti": "⬅️ Büro-Übersicht",
    "➕ Fotoğraf / Video Ekle": "➕ Foto / Video hinzufügen",
    "📸 Portföye Fotoğraf Ekle": "📸 Objektfoto hinzufügen",
    "📸 Şimdi Fotoğraf Ekle": "📸 Jetzt Foto hinzufügen",
    "📸 Tümünü Albüm Gönder": "📸 Alle als Album senden",
    "⬅️ Medya Listesi": "⬅️ Medienliste",
    "⬅️ Medya Yönetimine Dön": "⬅️ Zur Medienverwaltung",
    "⭐ Kapak Yap": "⭐ Als Titelbild",
    "🏷 Oda Etiketi": "🏷 Raum-Label",
    "🗑 Bu Medyayı Sil": "🗑 Medium löschen",
    "🗑 Bu Kareyi Ele": "🗑 Aufnahme verwerfen",
    "💚 Satılık": "🏷 Kauf",
    "🏷 Satılık": "🏷 Kauf",
    "🔑 Kiralık": "🔑 Miete",
    "🏷 Satılık Arıyor": "🏷 Sucht Kauf",
    "🔑 Kiralık Arıyor": "🔑 Sucht Miete",
    "🟢 Aktif": "🟢 Aktiv",
    "🟡 Opsiyonlu": "🟡 Reserviert",
    "🔴 Satıldı/Kiralandı": "🔴 Verkauft/Vermietet",
    "🔴 Satılan": "🔴 Verkauft",
    "⚪ Pasif": "⚪ Inaktiv",
    "⚪ Silme, Pasife Al": "⚪ Nicht löschen, inaktivieren",
    "✅ Evet, Kalıcı Sil": "✅ Ja, endgültig löschen",
    "✅ Onayla ve Kalıcı Sil": "✅ Freigeben & löschen",
    "🗑 Silme Talepleri": "🗑 Löschanträge",
    "⬅️ Silme Talepleri": "⬅️ Zurück zu Löschanträgen",

    # Tasarım & Reels Stüdyosu
    "🏛 Editoryal Lüks (Story + Post)": "🏛 Editorial Luxury (Story + Post)",
    "🤍 Minimalist Mimari (Story + Post)": "🤍 Minimalist (Story + Post)",
    "🎯 Kurumsal Yatırım (Story + Post)": "🎯 Investment (Story + Post)",
    "🎠 Karusel (Lüks)": "🎠 Karussell (Luxury)",
    "🎠 Karusel (Mimari)": "🎠 Karussell (Minimalist)",
    "🏆 \"SATILDI / KİRALANDI\" Paylaşım Kartı Üret": "🏆 \"VERKAUFT / VERMIETET\"-Karte",
    "🏆 SATILDI / KİRALANDI Kartı": "🏆 VERKAUFT / VERMIETET-Karte",
    "🎯 Fotoğraf Seç & Sırala": "🎯 Fotos wählen & sortieren",
    "📹 Özel Fotoğraf / Ham Video At": "📹 Eigenes Foto / Rohvideo",
    "⚡ Hızlı Reels (WC/Kiler Hariç)": "⚡ Quick-Reels (ohne WC/Abst.)",
    "⬅️ Reels Menüsüne Dön": "⬅️ Zurück zum Reels-Menü",
    "🎬 Gönderdiklerimle Reels Üret": "🎬 Reels mit Uploads erstellen",
    "🔇 Müziği Kapat (Sessiz)": "🔇 Ohne Ton (Stumm)",
    "🔊 Varsayılan Müziği Kullan": "🔊 Standard-Musik verwenden",
    "📈 Haftalık Rapor": "📈 Wochenbericht",
    "🎵 Reels Müzikleri": "🎵 Reels-Musik",
    "🎵 Müzik Ekle (MP3 At)": "🎵 Musik hochladen (MP3)",
    "🏛 Yetki Belgesi No": "🏛 Gewerbeerlaubnis-Nr.",
    "🇹🇷 Türkçe Metin": "🇹🇷 Türkisch",
    "🇩🇪 Deutsch Text": "🇩🇪 Deutsch",
    "🇬🇧 English Text": "🇬🇧 Englisch",

    # Sosyal Medya Kuyruğu
    "📸 Instagram": "📸 Instagram",
    "📘 Facebook": "📘 Facebook",
    "🎵 TikTok": "🎵 TikTok",
    "💬 WhatsApp Kanal": "💬 WhatsApp-Kanal",
    "🚀 Tümü (IG + FB + WA Kanal)": "🚀 Alle (IG + FB + WA-Kanal)",

    # Portföy Ekleme Sihirbazı & Düzenleme
    "🏢 Daire": "🏢 Wohnung",
    "🏡 Villa": "🏡 Villa",
    "🏗 Arsa": "🏗 Baugrundstück",
    "🌾 Tarla": "🌾 Ackerland",
    "🏪 İşyeri": "🏪 Gewerbe",
    "⚡ Hızlı: Kütahya / Merkez": "⚡ Schnell: Kütahya / Merkez",
    "📍 Kütahya (Standart)": "📍 Kütahya (Standard)",
    "📍 Kütahya / Merkez": "📍 Kütahya / Merkez",
    "Kütahya (Genel)": "Kütahya (Allgemein)",
    "✍️ Başka İl (Elle Yaz)": "✍️ Andere Stadt eingeben",
    "✍️ Başka İlçe (Elle Yaz)": "✍️ Anderen Bezirk eingeben",
    "Yok / Arsa": "Keine / Grundstück",
    "📸 Oda Oda Çek (Saha Modu)": "📸 Raum für Raum (Vor Ort)",
    "📂 Toplu / Manuel Yükle (Galeri)": "📂 Sammel-Upload (Galerie)",
    "⏭ Şimdilik Medyasız Kaydet": "⏭ Ohne Medien speichern",
    "✅ Yüklemeyi Bitir ve Kaydet": "✅ Upload beenden & speichern",
    "✅ Yüklemeyi Bitir": "✅ Upload beenden",
    "➡️ Sonraki Oda": "➡️ Nächster Raum",
    "⏭ Bu Odayı Geç": "⏭ Raum überspringen",
    "📌 Başlığı Güncelle": "📌 Titel aktualisieren",
    "💰 Fiyatı Güncelle": "💰 Preis aktualisieren",
    "✨ Özellikler": "✨ Ausstattung",
    "📝 Açıklama": "📝 Beschreibung",
    "🔒 Mal Sahibi / Not": "🔒 Eigentümer / Notiz",
    "📍 Konum Pin": "📍 Standort-Pin",
    "🛡 EİDS Kodu": "🛡 EİDS-Code",
    "🔗 İlan Linki": "🔗 Inseratslink",

    # Oda & Anket etiketleri (yalnızca UI seçim butonları)
    "Salon": "Wohnzimmer",
    "Mutfak": "Küche",
    "Yatak Odası": "Schlafzimmer",
    "Banyo": "Bad",
    "Ebeveyn Banyosu": "Elternbad",
    "Balkon": "Balkon",
    "Teras": "Terrasse",
    "Kiler": "Abstellraum",
    "Alaturka WC": "Gäste-WC",
    "Bina Dışı / Manzara": "Außen / Aussicht",
    "Yol / Cephe": "Straße / Front",
    "Parsel / Harita": "Flurstück / Karte",
    "Genel": "Allgemein",

    # Talepler & Satıcılar
    "➕ Yeni Müşteri Talebi Ekle": "➕ Neues Kundengesuch",
    "🏠 Uyan Portföyleri Gör": "🏠 Passende Objekte",
    "✅ Talebi Kapat": "✅ Gesuch schließen",
    "❌ Talebi Reddet": "❌ Gesuch ablehnen",
    "⬅️ Talebe Dön": "⬅️ Zurück zum Gesuch",
    "⬅️ Açık Talepler": "⬅️ Offene Gesuche",
    "🌐 Bölge Farketmez": "🌐 Lage beliebig",
    "🌐 Farketmez": "🌐 Beliebig",
    "➕ Portföye Çevir": "➕ In Objekt umwandeln",
    "✅ Arandı / Başvuruyu Kapat": "✅ Kontaktiert / Schließen",
    "⬅️ Başvurular": "⬅️ Eigentümer-Anfragen",

    # FSBO Arama & Takip
    "🆕 Yeni": "🆕 Neu",
    "🏘 Mahalle Seç": "🏘 Stadtteil wählen",
    "🏘 Mahalleler": "🏘 Stadtteile",
    "🏘 Mahalle Mahalle Ara": "🏘 Nach Stadtteil abrufen",
    "🏘 Diğer Mahalleler": "🏘 Weitere Stadtteile",
    "🏢 Ofis Arşivi": "🏢 Makler-Archiv",
    "💬 İtiraz Kartları": "💬 Einwand-Leitfäden",
    "💬 İtiraz": "💬 Einwand",
    "➕ Manuel Ekle": "➕ Manuell anlegen",
    "⬅️ FSBO": "⬅️ FSBO",
    "⬅️ FSBO Menüsü": "⬅️ FSBO-Menü",
    "⬅️ Kartlar": "⬅️ Karten",
    "⬅️ Kayda Dön": "⬅️ Zurück zum Eintrag",
    "↩️ FSBO'ya Geri Al": "↩️ Zurück zu FSBO",
    "📞 FSBO Kartını Aç": "📞 FSBO-Karte öffnen",
    "⏰ +25 Gün Hatırlat": "⏰ +25 Tage erinnern",
    "✅ Görüşüldü": "✅ Kontaktiert",
    "✅ Görüşüldü (+15g)": "✅ Kontaktiert (+15T)",
    "📵 Ulaşılamadı": "📵 Nicht erreicht",
    "🔁 Tekrar Aranacak": "🔁 Wiedervorlage",
    "📅 Randevu Alındı": "📅 Termin vereinbart",
    "📅 Randevu": "📅 Termin",
    "🗂 Eski Müşteri": "🗂 Bestandskunde",
    "🚫 Olumsuz": "🚫 Abgelehnt",
    "⏰ +3 Gün": "⏰ +3 Tage",
    "⏰ +7 Gün": "⏰ +7 Tage",
    "⏰ +25 Gün": "⏰ +25 Tage",
    "⏰ +25 Gün Takip": "⏰ +25 Tage Wiedervorlage",
    "⏰ 3 Gün Sonra": "⏰ In 3 Tagen",
    "⏰ 15 Gün Sonra": "⏰ In 15 Tagen",
    "⏰ 25 Gün Sonra (İlan Süresi Dolarken)": "⏰ In 25 Tagen (Ablauf)",
    "⏰ 25. Gün / Süre Dolarken": "⏰ Tag 25 / Ablauf",
    "⏰ 30 Gün Sonra": "⏰ In 30 Tagen",
    "⏰ 60 Gün Sonra": "⏰ In 60 Tagen",
    "⏭ Hatırlatma Kurma": "⏭ Keine Erinnerung",
    "🙋‍♂️ Bana Ata": "🙋‍♂️ Mir zuweisen",
    "🙋\u200d♂️ Bana Ata": "🙋‍♂️ Mir zuweisen",
    "📞 Bilgileri Tekrar Getir": "📞 Kontaktdaten abrufen",
    "🚫 \"Emlakçıyla çalışmıyorum\"": "🚫 \"Kein Makler\"",
    "💰 \"Komisyon vermek istemiyorum\"": "💰 \"Keine Provision\"",
    "🏠 \"Önce kendim deneyeceğim\"": "🏠 \"Erst privat versuchen\"",

    # Danışman Yönetimi (Admin)
    "👥 Danışman & Bölge Yönetimi": "👥 Berater- & Gebietsverwaltung",
    "📍 Bölge Ata / Düzenle (Liste)": "📍 Gebiete zuweisen (Liste)",
    "✍️ Bölge Adını Elle Yaz": "✍️ Gebiet manuell eingeben",
    "🧹 Atanan Bölgeleri Temizle": "🧹 Gebiete leeren",
    "🚫 Danışman Yetkisini Kapat": "🚫 Zugang sperren",
    "✅ Onayla (Yetki Ver)": "✅ Freigeben",
    "⬅️ Danışman Listesi": "⬅️ Beraterliste",
    "⬅️ Danışman Yönetimi": "⬅️ Beraterverwaltung",
    "⬅️ Danışmana Dön": "⬅️ Zurück zum Berater",
    "✅ Kaydet / Danışmana Dön": "✅ Speichern / Zurück",
    "💾 Veritabanını Telegram'a Yedekle": "💾 Datenbank sichern (Telegram)",
}

_SURVEY_ITEM_DE: Dict[str, str] = {
    "Kiler": "Abstellraum",
    "Alaturka WC": "Gäste-WC",
    "Ebeveyn Banyosu": "Elternbad",
    "Giyinme Odası": "Ankleidezimmer",
    "Balkon": "Balkon",
    "Teras": "Terrasse",
    "Kapalı Otopark": "Tiefgarage",
    "Asansör": "Aufzug",
    "Site İçi": "Wohnanlage",
    "Havuz": "Pool",
    "Deniz Manzaralı": "Meerblick",
    "Yerden Isıtma": "Fußbodenheizung",
    "Eşyalı": "Möbliert",
    "Krediye Uygun": "Kreditfähig",
    "Müstakil Tapu": "Alleineigentum-Grundbuch",
    "Hisseli Tapu": "Anteiliges Grundbuch",
    "İmarlı": "Bauland",
    "Konut İmarlı": "Wohnbaugebiet",
    "Ticari İmarlı": "Gewerbegebiet",
    "Sanayi İmarlı": "Industriegebiet",
    "Yola Cepheli": "Straßenfront",
    "Köşe Parsel": "Eckgrundstück",
    "Elektrik Var": "Strom vorhanden",
    "Su Var": "Wasser vorhanden",
    "Doğalgaz Var": "Erdgas vorhanden",
    "Altyapı Hazır": "Erschlossen",
    "Takasa Uygun": "Tausch möglich",
}

_REGEX_BUTTON_RULES: List[Tuple[re.Pattern[str], object]] = [
    (re.compile(r"^🆕 İncelenmemiş FSBO'lar \((\d+)\)$"), lambda m: f"🆕 Ungeprüfte FSBO ({m.group(1)})"),
    (re.compile(r"^⏰ Bugün Ara \((\d+)\)$"), lambda m: f"⏰ Heute anrufen ({m.group(1)})"),
    (re.compile(r"^✅ Bitir ve Kaydet \((\d+)\)$"), lambda m: f"✅ Abschließen & speichern ({m.group(1)})"),
    (re.compile(r"^✅ Kaydet \((\d+) medya\)$"), lambda m: f"✅ Speichern ({m.group(1)} Medien)"),
    (re.compile(r"^✅ Yüklemeyi Bitir \((\d+) yeni eklendi\)$"), lambda m: f"✅ Upload beenden ({m.group(1)} neu)"),
    (re.compile(r"^✅ Çekimi Bitir ve Kaydet \((\d+) medya\)$"), lambda m: f"✅ Aufnahme speichern ({m.group(1)} Medien)"),
    (re.compile(r"^✨ Otomatik Kullan: (.+)$"), lambda m: f"✨ Automatisch: {m.group(1)}"),
    (re.compile(r"^➡️ Anketi Bitir \((\d+) seçili\)$"), lambda m: f"➡️ Umfrage beenden ({m.group(1)} gewählt)"),
    (re.compile(r"^🎬 Reels Üret \((\d+) medya\)$"), lambda m: f"🎬 Reels erstellen ({m.group(1)} Medien)"),
    (re.compile(r"^🎬 Seçilenlerle Reels Üret \((\d+)\)$"), lambda m: f"🎬 Reels mit Auswahl ({m.group(1)})"),
    (re.compile(r"^🏘 (.+?) \((\d+) ilan\)$"), lambda m: f"🏘 {m.group(1)} ({m.group(2)} Ins.)"),
    (re.compile(r"^🗑 Silme Taleplerini Gör \((\d+)\)$"), lambda m: f"🗑 Löschanträge ansehen ({m.group(1)})"),
    (re.compile(r"^(.+) \(Yönetici\)$"), lambda m: f"{m.group(1)} (Admin)"),
    (re.compile(r"^(.+) — ✅ Onayla$"), lambda m: f"{m.group(1)} — ✅ Freigeben"),
    (re.compile(r"^(✅ )?🏛 Lüks$"), lambda m: f"{m.group(1) or ''}🏛 Luxury"),
    (re.compile(r"^(✅ )?🎯 Yatırım$"), lambda m: f"{m.group(1) or ''}🎯 Investment"),
    (re.compile(r"^(✅ )?🤍 Mimari$"), lambda m: f"{m.group(1) or ''}🤍 Minimalist"),
]


def ui_t(lang: str, tr_text: str, de_text: str) -> str:
    """Seçili danışman diline göre arayüz metni döndürür."""
    return de_text if lang == "de" else tr_text


def translate_button_label(text: str, lang: str = "tr") -> str:
    """Yalnızca bot arayüz buton etiketlerini Almancaya çevirir (ilan/kişi verilerine dokunmaz)."""
    if lang != "de" or not text:
        return text
    if text in BUTTON_DE:
        return BUTTON_DE[text]
    for prefix in ("✅ ", "⬜ "):
        if text.startswith(prefix):
            inner = text[len(prefix):]
            if inner in _SURVEY_ITEM_DE:
                return f"{prefix}{_SURVEY_ITEM_DE[inner]}"
    for pat, fn in _REGEX_BUTTON_RULES:
        m = pat.match(text)
        if m:
            return fn(m)
    return text


def _clone_inline_btn(btn: InlineKeyboardButton, lang: str) -> InlineKeyboardButton:
    new_text = translate_button_label(btn.text, lang)
    return InlineKeyboardButton(
        text=new_text,
        url=btn.url,
        callback_data=btn.callback_data,
        web_app=btn.web_app,
        login_url=btn.login_url,
        switch_inline_query=btn.switch_inline_query,
        switch_inline_query_current_chat=btn.switch_inline_query_current_chat,
        pay=btn.pay,
    )


def localize_kb(markup: Optional[object], lang: str = "tr") -> Optional[object]:
    """InlineKeyboardMarkup veya ReplyKeyboardMarkup buton etiketlerini yerelleştirir."""
    if markup is None or lang != "de":
        return markup
    if isinstance(markup, InlineKeyboardMarkup):
        new_rows = [[_clone_inline_btn(b, lang) for b in row] for row in markup.inline_keyboard]
        return InlineKeyboardMarkup(new_rows)
    if isinstance(markup, ReplyKeyboardMarkup):
        new_rows = []
        for row in markup.keyboard:
            new_row = []
            for cell in row:
                if isinstance(cell, KeyboardButton):
                    new_row.append(
                        KeyboardButton(
                            text=translate_button_label(cell.text, lang),
                            request_contact=cell.request_contact,
                            request_location=cell.request_location,
                            web_app=cell.web_app,
                        )
                    )
                else:
                    new_row.append(translate_button_label(str(cell), lang))
            new_rows.append(new_row)
        return ReplyKeyboardMarkup(
            new_rows,
            resize_keyboard=markup.resize_keyboard,
            one_time_keyboard=markup.one_time_keyboard,
            is_persistent=markup.is_persistent,
            selective=markup.selective,
            input_field_placeholder=markup.input_field_placeholder,
        )
    return markup


def reply_btn_regex(tr_label: str) -> str:
    """Reply klavye butonunun hem Türkçe hem Almanca metnini eşleyen regex döndürür."""
    de_label = BUTTON_DE.get(tr_label)
    if not de_label or de_label == tr_label:
        return f"^{re.escape(tr_label)}$"
    return f"^({re.escape(tr_label)}|{re.escape(de_label)})$"


def matches_reply_btn(text: str, *tr_labels: str) -> bool:
    """Gelen mesajın verilen TR buton veya Almanca karşılığıyla eşleşip eşleşmediğini kontrol eder."""
    cleaned = (text or "").strip()
    for lbl in tr_labels:
        if cleaned == lbl or cleaned == BUTTON_DE.get(lbl):
            return True
    return False
