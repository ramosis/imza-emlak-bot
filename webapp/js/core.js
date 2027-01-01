const tgApp = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
if (tgApp) { tgApp.ready(); tgApp.expand(); }

const params = new URLSearchParams(location.search);
const apiKey = params.get("key") || "";
const uid = params.get("uid") || "0";

const I18N = {
  tr: {
    doc_title: "İmza GYO — Tek Ekran Ofis Paneli",
    brand: "İMZA GYO • OFİS",
    nb_all: "Tüm Mahalleler",
    nb_all_open: "Tüm Açık Mahalleler",
    tab_listings: "🏠 Portföyler",
    tab_requests: "👥 Talepler",
    tab_sellers: "🤝 Satıcılar",
    tab_contacts: "📇 Rehber",
    tab_recs: "🧭 Bölge Öneri",
    btn_blacklist: "🚫 Kara Liste",
    bl_prompt: "Kara liste sebebi (ör. Bir daha aranmak istemiyor / gergin görüşme):",
    multi_listing_lbl: "Bu numarada",
    multi_listing_unit: "ilan var",
    tab_market: "📈 Piyasa",
    tab_stats: "📊 Özet",
    age_all: "Yaş: Tümü",
    site_all: "Site: Tümü",
    site_yes: "🏢 Site İçi",
    site_no: "🏠 Standart",
    ph_builder: "Müteahhit / Site / Proje Adı",
    mkt_loading: "Kütahya piyasa endeksi hesaplanıyor...",
    mkt_empty: "Bu filtre için yeterli m² verisi yok.",
    mkt_med_m2: "Medyan TL/m²",
    mkt_samples: "Örneklem İlan",
    mkt_site_prem: "Site İçi Primi",
    mkt_mapped: "Haritada Konumlu",
    mkt_map_head: "🗺 KÜTAHYA CANLI m² HARİTASI",
    mkt_map_empty: "Haritada gösterilecek koordinatlı ilan henüz yok (yeni detay çekildikçe pinler otomatik düşer).",
    mkt_nb_head: "📍 MAHALLE BAZLI m² FİYAT ENDEKSİ (MEDYAN)",
    mkt_age_head: "🏗 BİNA YAŞINA GÖRE m² DEĞERİ",
    mkt_builder_head: "🏢 MÜTEAHHİT / PROJE BAZLI m² DEĞERİ",
    mkt_feat_head: "🏷 ÖZELLİK & DURUM ETKİSİ (TL/m²)",
    mkt_deal: "🔥 Fırsat",
    mkt_high: "⚠️ Piyasa Üstü",
    mkt_fair: "📊 Piyasa",
    mkt_amort: "Amortisman",
    mkt_yr: "yıl",
    days_30: "📅 Son 30 Gün",
    days_90: "📅 Son 90 Gün",
    days_180: "📅 Son 6 Ay",
    days_all: "📅 Tümü",
    src_all: "Kaynak: Tümü",
    src_fsbo: "👤 Sahibinden",
    src_agency: "🏢 Emlak Ofisi",
    src_builder: "🏗 Müteahhit / İnşaat",
    src_bank: "🏦 Bankadan",
    src_portfolio: "🏠 Portföyümüz",
    price_date_lbl: "Fiyat Tarihi",
    price_drop_lbl: "📉 Fiyat Düştü",
    price_rise_lbl: "📈 Fiyat Arttı",
    sub_unreviewed: "🆕 İncelenmemiş",
    sub_recall: "⏰ Yeniden Ara",
    sub_explore: "🔎 Tüm Kütahya",
    sub_agency: "🏢 Ofis Arşivi",
    region_lock_msg: "📍 Kendi bölgeniz gösteriliyor. Başka mahalle bilgisi için:",
    btn_open_explore: "🔎 Tüm Kütahya (Bilgi)",
    ro_badge: "🔒 Bilgi Modu",
    ro_owner_lbl: "Bölge Sorumlusu",
    ro_phone_locked: "🔒 İletişim bilgisi bölge koruması nedeniyle gizlidir.",
    ro_own_unfinished: "🔒 Serbest bölge — kendi bölgenizde açık kayıt olduğu için salt-okunur görüntüleniyor.",
    btn_refer_owner: "🤝 Bölge Danışmanına Yönlendir / Bilgi İste",
    btn_refer_office: "🤝 Ofis Yönetimine Bilgi Talebi Gönder",
    refer_prompt: "Bölge danışmanına iletilecek kısa not (ör. Müşterim 3+1 arıyor, detay/randevu rica ediyorum):",
    refer_sent: "✅ Bilgi / ortak işlem talebi iletildi:",
    refer_err: "❌ Talep gönderilemedi.",
    focus_all: "Tümü",
    focus_req: "🎯 Talep",
    focus_drop: "📉 Fiyatı Düşen",
    focus_swap: "🔄 Takas",
    focus_urgent: "⚡ Acil",
    focus_sale: "🏷 Satılık",
    focus_rent: "🔑 Kiralık",
    rooms_all: "Oda: Tümü",
    rooms_studio: "1+0 / Stüdyo",
    rooms_5p: "5+ ve üzeri",
    min_price_ph: "Min TL",
    max_price_ph: "Max TL",
    btn_reset: "Sıfırla",
    q_search_ph: "🔎 Kod, başlık, mahalle...",
    st_active: "🟢 Aktif",
    st_passive: "🟡 Pasif",
    st_sold: "🔵 Satıldı/Kir.",
    btn_new_listing: "➕ Yeni İlan",
    lt_all: "Tür: Tümü",
    btn_view_cards: "🃏 Kart",
    btn_view_list: "📋 Liste",
    btn_present_mode: "✨ Sunum",
    btn_exit_present: "🔓 Danışman Modu",
    brand_present: "İMZA GYO • MÜŞTERİ SUNUMU",
    client_q_ph: "🔎 Bölge, oda, başlık...",
    btn_close_lb: "✕ Kapat",
    tap_zoom: "🔍 Büyüt",
    lbl_features: "✨ Özellikler",
    lbl_desc: "📝 Açıklama",
    lbl_owner_short: "🔒 Mal Sahibi",
    btn_edit_share: "✏️ Düzenle / Paylaş",
    btn_present_this: "✨ Müşteriye Göster",
    status_prefix: "Durum:",
    empty_props_cards: "🔍 Bu kritere uygun portföy bulunamadı.",
    footer_agency_present: "🏢 İmza GYO • Portföy Sunum Kartı",
    req_flex_info: "🎯 +%15 Bütçe Esnekliği Aktif",
    btn_new_request: "➕ Yeni Müşteri Talebi",
    rec_source_lbl: "Kaynak Mahalle:",
    btn_calc: "Hesapla",
    btn_prev: "◀️ Önceki",
    btn_next: "Sonraki ▶️",
    note_ph: "📝 Görüşme notu ekle (isteğe bağlı)...",
    loading: "Yükleniyor...",
    loading_more: "⏳ Sonraki ilanlar yükleniyor...",
    act_contacted: "✅ Görüşüldü",
    act_unreachable: "📵 Ulaşılamadı",
    act_3d: "🗓 3 Gün Sonra",
    act_7d: "📅 1 Hafta Sonra",
    act_expire: "⏳ Yayından Kalkınca",
    act_agency: "🏢 Emlak Ofisi",
    act_restore: "↩️ Yanlışlıkla İşaretlendi — FSBO'ya Geri Al",
    swipe_hint: "Sağa/Sola Kaydır = Geçiş",
    empty_cards: "🎉 Bu listede bekleyen kayıt kalmadı!",
    prev_photo: "‹ Foto",
    next_photo: "Foto ›",
    call_now: "📞 Hemen Ara:",
    phone_lbl: "📞 Telefon:",
    phone_missing: "Belirtilmemiş",
    opp_prefix: "🧭 Önerilen Komşu Bölge (FSBO Skoru:",
    match_head: "Müşteri Talebiyle Uyuşuyor",
    match_flex: "+%15 esneklik",
    gross: "Brüt",
    net: "Net",
    unreviewed_pill: "🆕 İncelenmemiş",
    off_market: "🔴 Yayından Kalktı",
    skip_neg: "🚫 Olumsuz",
    no_price: "Fiyat Yok",
    open_browser: "🔗 İlanı Tarayıcıda Aç",
    open_map: "📍 Haritada Gör (Google Maps)",
    sale_lbl: "Satılık",
    rent_lbl: "Kiralık",
    devren_sale_lbl: "Devren Satılık",
    devren_rent_lbl: "Devren Kiralık",
    kat_karsiligi_lbl: "Kat Karşılığı",
    devren_sale_short: "🏪 Devren Sat.",
    devren_rent_short: "🏪 Devren Kir.",
    pt_all: "Tip: Tümü",
    ph_floor: "Kat (ör. 3. Kat)",
    ph_dues: "Aidat TL",
    ph_age: "Bina Yaşı (ör. 5)",
    ph_heating: "Isıtma (ör. Kombi)",
    ph_ada: "Ada No",
    ph_parsel: "Parsel No",
    ph_zoning: "İmar Durumu (ör. Konut İmarlı)",
    ph_area_land: "Alan (m²)",
    ph_desc: "Açıklama...",
    ph_features: "Özellikler (virgülle)...",
    ph_owner_name: "Mal Sahibi Adı (Gizli)",
    ph_owner_phone: "Mal Sahibi Tel (Gizli)",
    lbl_dues: "Aidat",
    lbl_age: "Yaş",
    lbl_ada_parsel: "Ada/Parsel",
    lbl_zoning: "İmar",
    lbl_not_configured: "Kurulu değil",
    lbl_copy_text: "📋 İlan Metni Kopyala:",
    msg_copied: "✅ Metin panoya kopyalandı!",
    btn_del_prop: "🗑 Portföyü Sil",
    btn_del_prop_req: "🗑 Silme Talebi Gönder",
    confirm_del_prop: "Bu portföy silinsin mi / silme talebi gönderilsin mi?",
    msg_del_requested: "📩 Silme talebiniz yönetici onayına gönderildi.",
    listings_loading: "Portföyler yükleniyor...",
    listings_empty: 'Portföy bulunamadı. "➕ Yeni İlan" ile ekleyebilirsiniz.',
    detail_loading: "Detay açılıyor...",
    detail_err: "İlan açılamadı.",
    back_list: "⬅️ Listeye Dön",
    no_photo_yet: "Henüz fotoğraf yok",
    ph_title: "Başlık",
    ph_price: "Fiyat",
    ph_gross: "Brüt m²",
    ph_net: "Net m²",
    ph_nb: "Mahalle",
    ph_eids: "EİDS Kodu",
    btn_save: "💾 Güncelle",
    btn_add_photo: "📸 Foto Ekle",
    btn_cam_photo: "📷 Foto Çek",
    btn_gal_photo: "🖼 Galeri (Çoklu)",
    lbl_staged_photos: "📸 Eklenecek Fotoğraflar:",
    lbl_cover_badge: "⭐ Kapak",
    confirm_del_photo: "Bu fotoğraf silinsin mi?",
    msg_upload_ok_n: "fotoğraf eklendi!",
    btn_story: "🎨 Story Üret → TG",
    btn_post: "🖼 Post Üret → TG",
    social_head: "📣 Sosyal Medyaya Kuyrukla:",
    wa_chan: "WA Kanal",
    btn_queue_pub: "📤 Seçili Platformlara Gönder",
    msg_updated: "✅ Portföy güncellendi!",
    msg_update_err: "❌ Güncelleme hatası",
    msg_uploading: "⏳ Fotoğraf yükleniyor...",
    msg_upload_err: "❌ Yükleme başarısız",
    msg_studio_gen: "🎨 Tasarım üretiliyor...",
    msg_studio_err: "Hata (önce fotoğraf ekleyin)",
    msg_queued: "yayın kuyruğuna eklendi (30 sn içinde işlenir).",
    msg_platform: "platform",
    msg_queue_err: "❌ Kuyruk hatası",
    new_prop_head: "➕ YENİ PORTFÖY",
    btn_cancel: "İptal",
    ph_title_req: "İlan başlığı...",
    ph_dist: "İlçe",
    ph_nb_ex: "Mahalle (ör. Alipaşa)",
    ph_rooms_ex: "Oda (ör. 3+1)",
    ph_price_tl: "Fiyat TL",
    btn_create_prop: "✅ Portföyü Kaydet",
    warn_title: "⚠️ Başlık zorunludur.",
    err_save: "❌ Kaydedilemedi.",
    reqs_loading: "Talepler yükleniyor...",
    reqs_empty: "Açık müşteri talebi yok.",
    any_lbl: "Farketmez",
    lbl_max: "Maks",
    lbl_matched_props: "Eşleşen Portföy:",
    btn_view_matches: "🎯 Eşleşmeleri Gör",
    btn_close: "✅ Kapat",
    matches_loading: "Portföy + FSBO eşleşmeleri taranıyor...",
    btn_back_reqs: "⬅️ Taleplere Dön",
    head_matched_props: "🏠 EŞLEŞEN PORTFÖYLER (+%15 Esnek)",
    empty_matched_props: "Eşleşen aktif portföy yok.",
    head_matched_fsbo: "📞 EŞLEŞEN FSBO İLANLARI",
    empty_matched_fsbo: "Eşleşen FSBO yok.",
    fsbo_cand: "FSBO ADAY",
    btn_open: "🔗 Aç",
    new_req_head: "➕ YENİ MÜŞTERİ TALEBİ",
    ph_client: "Müşteri Ad Soyad...",
    ph_phone: "Telefon (05xx...)",
    ph_nb_req: "Mahalle (ör. Bölücek)",
    ph_min_sqm: "Min m²",
    ph_max_sqm: "Maks m²",
    sqm_net_opt: "Net m²",
    sqm_gross_opt: "Brüt m²",
    ph_budget: "Maksimum Bütçe TL (+%15 esneklik otomatik eklenir)",
    btn_save_req: "✅ Talebi Kaydet",
    warn_client: "⚠️ Müşteri adı zorunludur.",
    sellers_loading: "Satıcı başvuruları yükleniyor...",
    sellers_empty: "Bekleyen satıcı başvurusu yok.",
    btn_convert_prop: "➕ Portföye Çevir",
    recs_loading: "Mahalle grafiği hesaplanıyor...",
    recs_empty: "Öneri bulunamadı.",
    rec_spill: "Yayılım:",
    rec_density: "Yoğunluk:",
    rec_public: "Kamu Bonusu:",
    stats_loading: "Ofis özeti yükleniyor...",
    stats_err: "Özet alınamadı.",
    kpi_props: "Aktif Portföy",
    kpi_reqs: "Açık Talep",
    kpi_fsbo: "Açık FSBO",
    kpi_sellers: "Satıcı Başvurusu",
    kpi_pub: "Kuyruk / Bugün Yayın",
    kpi_wa: "WA Kalan Kota",
    photo_tasks_head: "📸 BEKLEYEN FOTOĞRAF GÖREVLERİ",
    weekly_head: "📈 HAFTALIK PERFORMANS RAPORU (SON 7 GÜN)",
    weekly_empty: "Son 7 günde kayıtlı danışman aktivitesi yok.",
    weekly_calls: "FSBO",
    weekly_appts: "Randevu",
    weekly_props: "Portföy",
    weekly_sold: "Satış",
    weekly_reqs: "Talep",
    btn_load_more: "➕ Daha Fazla Yükle",
    photo_tasks_empty: "Bekleyen fotoğraf görevi yok."
  },
  de: {
    doc_title: "İmza GYO — Office-Dashboard",
    brand: "İMZA GYO • BÜRO",
    nb_all: "Alle Stadtteile",
    nb_all_open: "Alle offenen Stadtteile",
    tab_listings: "🏠 Objekte",
    tab_requests: "👥 Gesuche",
    tab_sellers: "🤝 Eigentümer",
    tab_contacts: "📇 Kontakte",
    tab_recs: "🧭 Lagen-Tipp",
    btn_blacklist: "🚫 Sperrliste",
    bl_prompt: "Grund für Sperrliste (z. B. Möchte keine Anrufe):",
    multi_listing_lbl: "Diese Nummer hat",
    multi_listing_unit: "Inserate",
    tab_market: "📈 Markt",
    tab_stats: "📊 Übersicht",
    age_all: "Alter: Alle",
    site_all: "Anlage: Alle",
    site_yes: "🏢 Anlage/Site",
    site_no: "🏠 Standard",
    ph_builder: "Bauträger / Projektname",
    mkt_loading: "Marktindex wird berechnet...",
    mkt_empty: "Nicht genügend m²-Daten für diesen Filter.",
    mkt_med_m2: "Median TL/m²",
    mkt_samples: "Inserate",
    mkt_site_prem: "Anlagen-Prämie",
    mkt_mapped: "Auf Karte",
    mkt_map_head: "🗺 LIVE m²-KARTE KÜTAHYA",
    mkt_map_empty: "Noch keine Inserate mit GPS-Koordinaten vorhanden.",
    mkt_nb_head: "📍 m²-PREISINDEX NACH STADTTEIL (MEDIAN)",
    mkt_age_head: "🏗 m²-WERT NACH GEBÄUDEALTER",
    mkt_builder_head: "🏢 m²-WERT NACH BAUTRÄGER / PROJEKT",
    mkt_feat_head: "🏷 MERKMAL- & ZUSTANDSEFFEKT (TL/m²)",
    mkt_deal: "🔥 Gelegenheit",
    mkt_high: "⚠️ Über Markt",
    mkt_fair: "📊 Markt",
    mkt_amort: "Rendite",
    mkt_yr: "J.",
    days_30: "📅 Letzte 30 Tage",
    days_90: "📅 Letzte 90 Tage",
    days_180: "📅 Letzte 6 Mon.",
    days_all: "📅 Alle",
    src_all: "Quelle: Alle",
    src_fsbo: "👤 Privat (FSBO)",
    src_agency: "🏢 Maklerbüros",
    src_builder: "🏗 Bauträger",
    src_bank: "🏦 Bank",
    src_portfolio: "🏠 Unser Portfolio",
    price_date_lbl: "Preisdatum",
    price_drop_lbl: "📉 Preis gesenkt",
    price_rise_lbl: "📈 Preis erhöht",
    sub_unreviewed: "🆕 Ungeprüft",
    sub_recall: "⏰ Wiedervorlage",
    sub_explore: "🔎 Ganz Kütahya",
    sub_agency: "🏢 Makler-Archiv",
    region_lock_msg: "📍 Nur Ihr Gebiet aktiv. Für Infos zu anderen Stadtteilen:",
    btn_open_explore: "🔎 Ganz Kütahya (Info)",
    ro_badge: "🔒 Info-Modus",
    ro_owner_lbl: "Gebietsberater",
    ro_phone_locked: "🔒 Kontaktdaten sind durch Gebietsschutz ausgeblendet.",
    ro_own_unfinished: "🔒 Freies Gebiet — Nur Ansicht, solange offene Einträge im eigenen Gebiet bestehen.",
    btn_refer_owner: "🤝 An Gebietsberater weiterleiten / Info anfragen",
    btn_refer_office: "🤝 Info-Anfrage an Büroleitung senden",
    refer_prompt: "Kurze Notiz an den Gebietsberater (z. B. Mein Kunde sucht 3+1, bitte um Infos):",
    refer_sent: "✅ Info- / Kooperationsanfrage gesendet an:",
    refer_err: "❌ Anfrage konnte nicht gesendet werden.",
    focus_all: "Alle",
    focus_req: "🎯 Treffer",
    focus_drop: "📉 Preissenkung",
    focus_swap: "🔄 Tausch",
    focus_urgent: "⚡ Dringend",
    focus_sale: "🏷 Kauf",
    focus_rent: "🔑 Miete",
    rooms_all: "Zimmer: Alle",
    rooms_studio: "1+0 / Studio",
    rooms_5p: "5+ und mehr",
    min_price_ph: "Min. TL",
    max_price_ph: "Max. TL",
    btn_reset: "Zurücksetzen",
    q_search_ph: "🔎 Code, Titel, Stadtteil...",
    st_active: "🟢 Aktiv",
    st_passive: "🟡 Inaktiv",
    st_sold: "🔵 Verkauft/Verm.",
    btn_new_listing: "➕ Neues Objekt",
    lt_all: "Art: Alle",
    btn_view_cards: "🃏 Karten",
    btn_view_list: "📋 Liste",
    btn_present_mode: "✨ Präsentation",
    btn_exit_present: "🔓 Berater-Modus",
    brand_present: "İMZA GYO • KUNDENPRÄSENTATION",
    client_q_ph: "🔎 Stadtteil, Zimmer, Titel...",
    btn_close_lb: "✕ Schließen",
    tap_zoom: "🔍 Vergrößern",
    lbl_features: "✨ Ausstattung",
    lbl_desc: "📝 Beschreibung",
    lbl_owner_short: "🔒 Eigentümer",
    btn_edit_share: "✏️ Bearbeiten / Teilen",
    btn_present_this: "✨ Kunden zeigen",
    status_prefix: "Status:",
    empty_props_cards: "🔍 Keine passenden Objekte gefunden.",
    footer_agency_present: "🏢 İmza GYO • Objekt-Präsentation",
    req_flex_info: "🎯 +15% Budget-Toleranz aktiv",
    btn_new_request: "➕ Neues Gesuch",
    rec_source_lbl: "Ausgangslage:",
    btn_calc: "Berechnen",
    btn_prev: "◀️ Zurück",
    btn_next: "Weiter ▶️",
    note_ph: "📝 Gesprächsnotiz (optional)...",
    loading: "Wird geladen...",
    loading_more: "⏳ Weitere Inserate werden geladen...",
    act_contacted: "✅ Kontaktiert",
    act_unreachable: "📵 Nicht erreicht",
    act_3d: "🗓 In 3 Tagen",
    act_7d: "📅 In 1 Woche",
    act_expire: "⏳ Nach Ablauf",
    act_agency: "🏢 Maklerbüro",
    act_restore: "↩️ Irrtum — Zurück zu FSBO",
    swipe_hint: "Wischen = Weiter/Zurück",
    empty_cards: "🎉 Keine offenen Einträge mehr in dieser Liste!",
    prev_photo: "‹ Foto",
    next_photo: "Foto ›",
    call_now: "📞 Jetzt anrufen:",
    phone_lbl: "📞 Telefon:",
    phone_missing: "Nicht angegeben",
    opp_prefix: "🧭 Empfohlene Nachbarlage (FSBO-Score:",
    match_head: "Suchaufträge passen",
    match_flex: "+15% Toleranz",
    gross: "Brutto",
    net: "Netto",
    unreviewed_pill: "🆕 Ungeprüft",
    off_market: "🔴 Nicht mehr online",
    skip_neg: "🚫 Abgelehnt",
    no_price: "Kein Preis",
    open_browser: "🔗 Inserat im Browser öffnen",
    open_map: "📍 Auf Karte ansehen (Google Maps)",
    sale_lbl: "Kauf",
    rent_lbl: "Miete",
    devren_sale_lbl: "Ablöse Kauf",
    devren_rent_lbl: "Ablöse Miete",
    kat_karsiligi_lbl: "Gegen Wohnung",
    devren_sale_short: "🏪 Ablöse Kauf",
    devren_rent_short: "🏪 Ablöse Miete",
    pt_all: "Typ: Alle",
    ph_floor: "Etage (z.B. 3. OG)",
    ph_dues: "Hausgeld TL",
    ph_age: "Baujahr / Alter",
    ph_heating: "Heizung (z.B. Gas)",
    ph_ada: "Flur (Ada)",
    ph_parsel: "Flurstück (Parsel)",
    ph_zoning: "Widmung / Bauland",
    ph_area_land: "Fläche (m²)",
    ph_desc: "Beschreibung...",
    ph_features: "Ausstattung (kommagetrennt)...",
    ph_owner_name: "Eigentümer (Intern)",
    ph_owner_phone: "Eigentümer Tel. (Intern)",
    lbl_dues: "Hausgeld",
    lbl_age: "Alter",
    lbl_ada_parsel: "Ada/Parsel",
    lbl_zoning: "Widmung",
    lbl_not_configured: "Nicht eingerichtet",
    lbl_copy_text: "📋 Inseratstext kopieren:",
    msg_copied: "✅ Text kopiert!",
    btn_del_prop: "🗑 Objekt löschen",
    btn_del_prop_req: "🗑 Löschanfrage senden",
    confirm_del_prop: "Objekt wirklich löschen / Löschanfrage senden?",
    msg_del_requested: "📩 Löschanfrage an Admin gesendet.",
    listings_loading: "Objekte werden geladen...",
    listings_empty: 'Keine Objekte gefunden. Über "➕ Neues Objekt" anlegen.',
    detail_loading: "Details werden geladen...",
    detail_err: "Objekt konnte nicht geöffnet werden.",
    back_list: "⬅️ Zur Liste",
    no_photo_yet: "Noch keine Fotos",
    ph_title: "Titel",
    ph_price: "Preis",
    ph_gross: "Brutto m²",
    ph_net: "Netto m²",
    ph_nb: "Stadtteil",
    ph_eids: "EİDS-Code",
    btn_save: "💾 Speichern",
    btn_add_photo: "📸 Foto hinzufügen",
    btn_cam_photo: "📷 Kamera",
    btn_gal_photo: "🖼 Galerie (Mehrfach)",
    lbl_staged_photos: "📸 Ausgewählte Fotos:",
    lbl_cover_badge: "⭐ Titelbild",
    confirm_del_photo: "Dieses Foto löschen?",
    msg_upload_ok_n: "Foto(s) hochgeladen!",
    btn_story: "🎨 Story → TG",
    btn_post: "🖼 Post → TG",
    social_head: "📣 Social-Media-Warteschlange:",
    wa_chan: "WA Kanal",
    btn_queue_pub: "📤 An gewählte Plattformen senden",
    msg_updated: "✅ Objekt aktualisiert!",
    msg_update_err: "❌ Fehler beim Aktualisieren",
    msg_uploading: "⏳ Foto wird hochgeladen...",
    msg_upload_err: "❌ Upload fehlgeschlagen",
    msg_studio_gen: "🎨 Design wird erstellt...",
    msg_studio_err: "Fehler (zuerst Foto hinzufügen)",
    msg_queued: "in die Warteschlange gestellt (Versand in ca. 30 Sek.).",
    msg_platform: "Plattform(en)",
    msg_queue_err: "❌ Warteschlangen-Fehler",
    new_prop_head: "➕ NEUES OBJEKT",
    btn_cancel: "Abbrechen",
    ph_title_req: "Inseratstitel...",
    ph_dist: "Bezirk",
    ph_nb_ex: "Stadtteil (z.B. Alipaşa)",
    ph_rooms_ex: "Zimmer (z.B. 3+1)",
    ph_price_tl: "Preis TL",
    btn_create_prop: "✅ Objekt speichern",
    warn_title: "⚠️ Titel ist erforderlich.",
    err_save: "❌ Konnte nicht gespeichert werden.",
    reqs_loading: "Gesuche werden geladen...",
    reqs_empty: "Keine offenen Kundengesuche.",
    any_lbl: "Beliebig",
    lbl_max: "Max",
    lbl_matched_props: "Passende Objekte:",
    btn_view_matches: "🎯 Treffer ansehen",
    btn_close: "✅ Schließen",
    matches_loading: "Objekte + FSBO-Treffer werden geprüft...",
    btn_back_reqs: "⬅️ Zurück zu Gesuchen",
    head_matched_props: "🏠 PASSENDE OBJEKTE (+15% Toleranz)",
    empty_matched_props: "Keine passenden aktiven Objekte.",
    head_matched_fsbo: "📞 PASSENDE FSBO-INSERATE",
    empty_matched_fsbo: "Keine passenden FSBO-Inserate.",
    fsbo_cand: "FSBO-KANDIDAT",
    btn_open: "🔗 Öffnen",
    new_req_head: "➕ NEUES KUNDENGESUCH",
    ph_client: "Kundenname...",
    ph_phone: "Telefon (05xx...)",
    ph_nb_req: "Stadtteil (z.B. Bölücek)",
    ph_min_sqm: "Min m²",
    ph_max_sqm: "Max m²",
    sqm_net_opt: "Netto m²",
    sqm_gross_opt: "Brutto m²",
    ph_budget: "Max. Budget TL (+15% Toleranz automatisch)",
    btn_save_req: "✅ Gesuch speichern",
    warn_client: "⚠️ Kundenname ist erforderlich.",
    sellers_loading: "Eigentümer-Anfragen werden geladen...",
    sellers_empty: "Keine offenen Eigentümer-Anfragen.",
    btn_convert_prop: "➕ In Objekt umwandeln",
    recs_loading: "Stadtteil-Graph wird berechnet...",
    recs_empty: "Keine Empfehlungen gefunden.",
    rec_spill: "Abstrahlung:",
    rec_density: "Dichte:",
    rec_public: "Infrastruktur-Bonus:",
    stats_loading: "Büro-Übersicht wird geladen...",
    stats_err: "Übersicht konnte nicht geladen werden.",
    kpi_props: "Aktive Objekte",
    kpi_reqs: "Offene Gesuche",
    kpi_fsbo: "Offene FSBO",
    kpi_sellers: "Eigentümer-Anfragen",
    kpi_pub: "Warteschlange / Heute",
    kpi_wa: "WA Tageskontingent",
    photo_tasks_head: "📸 OFFENE FOTO-AUFGABEN",
    weekly_head: "📈 WOCHENBERICHT (LETZTE 7 TAGE)",
    weekly_empty: "Keine Berateraktivität in den letzten 7 Tagen.",
    weekly_calls: "FSBO",
    weekly_appts: "Termine",
    weekly_props: "Objekte",
    weekly_sold: "Verkauft",
    weekly_reqs: "Gesuche",
    btn_load_more: "➕ Mehr laden",
    photo_tasks_empty: "Keine offenen Foto-Aufgaben."
  }
};

const BATCH_SIZE = 25;
const PREFETCH_THRESHOLD = 5;
let cards = [];
let idx = 0;
let photoIdx = 0;
let totalMatching = 0;
let hasMore = false;
let isFetchingMore = false;
let fsboFetchPromise = null;
let deckGen = 0;
let fsboDir = 1;
let propDir = 1;
let propFetchPromise = null;
let uiLang = "tr";
let currentHub = "fsbo";
let fsboSub = "cards";
let currentFocus = "all";
let listingsView = "cards";
let clientMode = false;
let clientLt = "";
let propCards = [];
let propIdx = 0;
let propPhotoIdx = 0;
let propTotal = 0;
let propHasMore = false;
let propFetching = false;
let propDeckGen = 0;
let lbPhotos = [];
let lbLabels = [];
let lbIdx = 0;
let detailPhotos = [];
let stagedNewPhotos = [];

function t(key) {
  const dict = I18N[uiLang] || I18N.tr;
  return dict[key] !== undefined ? dict[key] : (I18N.tr[key] || key);
}

function applyMiniAppLang() {
  document.documentElement.lang = uiLang;
  document.title = t("doc_title");
  document.querySelectorAll("[data-i18n]").forEach(el => {
    const key = el.getAttribute("data-i18n");
    if (key) el.textContent = t(key);
  });
  document.getElementById("top-brand").textContent = clientMode ? t("brand_present") : t("brand");
  document.getElementById("min-price").placeholder = t("min_price_ph");
  document.getElementById("max-price").placeholder = t("max_price_ph");
  document.getElementById("q-search").placeholder = t("q_search_ph");
  document.getElementById("client-q").placeholder = t("client_q_ph");
  document.getElementById("note-input").placeholder = t("note_ph");
  const se = document.getElementById("stage-empty");
  if (se) se.textContent = t("loading");
  const nbOpt0 = document.querySelector('#nb-select option[value=""]');
  if (nbOpt0 && !nbOpt0.dataset.populated) nbOpt0.textContent = t("nb_all");
  updateBarForTab();
}

function apiHeaders(extra = {}) {
  const h = { ...extra };
  if (apiKey) h["X-Api-Key"] = apiKey;
  if (tgApp && tgApp.initData) h["X-Telegram-Init-Data"] = tgApp.initData;
  return h;
}

function openExternal(url) {
  if (!url) return;
  if (tgApp && typeof tgApp.openLink === "function") {
    try {
      tgApp.openLink(url);
      return;
    } catch {}
  }
  window.open(url, "_blank", "noopener");
}

function syncNavChrome() {
  const isFsbo = currentHub === "fsbo";
  const isPropCards = currentHub === "listings" && listingsView === "cards";
  document.getElementById("main-tabs").classList.toggle("hidden", clientMode);
  document.getElementById("exit-present-btn").classList.toggle("hidden", !clientMode);
  document.getElementById("client-filter-row").classList.toggle("hidden", !clientMode);
  document.getElementById("top-brand").textContent = clientMode ? t("brand_present") : t("brand");
  document.getElementById("fsbo-sub-row").classList.toggle("hidden", clientMode || !isFsbo);
  document.getElementById("fsbo-focus-row").classList.toggle("hidden", clientMode || !isFsbo);
  document.getElementById("fsbo-filter-row").classList.toggle("hidden", clientMode || !isFsbo);
  if (clientMode || !isFsbo) {
    const rb = document.getElementById("region-lock-banner");
    if (rb) rb.classList.add("hidden");
  }
  document.getElementById("nav-row").classList.toggle("hidden", !(isFsbo || isPropCards));
  document.getElementById("note-wrap").classList.toggle("hidden", clientMode || !isFsbo || fsboSub === "agency");
  document.getElementById("action-bar").classList.toggle("hidden", clientMode || !isFsbo);
  document.getElementById("nb-select").classList.toggle("hidden", clientMode || !isFsbo);
  document.getElementById("listings-filter-row").classList.toggle("hidden", clientMode || currentHub !== "listings");
  document.getElementById("listings-filter-row2").classList.toggle("hidden", clientMode || currentHub !== "listings");
  document.getElementById("requests-filter-row").classList.toggle("hidden", clientMode || currentHub !== "requests");
  document.getElementById("contacts-filter-row").classList.toggle("hidden", clientMode || currentHub !== "contacts");
  document.getElementById("recs-filter-row").classList.toggle("hidden", clientMode || currentHub !== "recs");
  document.getElementById("market-filter-row").classList.toggle("hidden", clientMode || currentHub !== "market");
}

function setHub(hub, btn) {
  currentHub = hub;
  if (hub !== "fsbo" && hub !== "listings") clientMode = false;
  document.querySelectorAll(".tabs .tab-btn").forEach(b => b.classList.remove("active"));
  if (btn) btn.classList.add("active");
  syncNavChrome();

  if (hub === "fsbo") { updateBarForTab(); loadCards(); }
  else if (hub === "listings") loadListings();
  else if (hub === "requests") loadRequests();
  else if (hub === "sellers") loadSellers();
  else if (hub === "contacts") loadContacts();
  else if (hub === "recs") loadRecs();
  else if (hub === "market") loadMarket();
  else if (hub === "stats") loadOverview();
}


function esc(s) {
  return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}


function renderHookChips(hooks, extraBuilder) {
  const list = Array.isArray(hooks) ? hooks : [];
  const chips = list.map(h => `<span class="hook-chip ${esc(h.category || "")}">${esc(h.label || h.key)}</span>`);
  if (extraBuilder) chips.push(`<span class="hook-chip social">🏢 ${esc(extraBuilder)}</span>`);
  return chips.length ? `<div class="spec-chips">${chips.join("")}</div>` : "";
}

function renderMarketEvalBadge(mev) {
  if (!mev || (!mev.bench_median_m2 && !mev.est_value_mid)) return "";
  const pps = Number(mev.price_per_sqm || 0).toLocaleString("tr-TR");
  const bench = Number(mev.bench_median_m2 || 0).toLocaleString("tr-TR");
  const sign = mev.delta_pct > 0 ? `+${mev.delta_pct}%` : `${mev.delta_pct}%`;
  const tag = mev.band === "deal" ? t("mkt_deal") : (mev.band === "high" ? t("mkt_high") : t("mkt_fair"));
  const estMid = Number(mev.est_value_mid || 0);
  const estLow = Number(mev.est_value_low || 0);
  const estHigh = Number(mev.est_value_high || 0);
  const lbl = esc(mev.bench_label || "") + (mev.sample_count && !(mev.bench_label || "").includes("n=") ? `, n=${mev.sample_count}` : "");
  const kindMap = { net: "Net", est_net: "Net*", gross: "Brüt", est_gross: "Brüt*" };
  const sqmLbl = kindMap[mev.sqm_kind] ? ` ${kindMap[mev.sqm_kind]}` : "";
  if (estMid > 0) {
    const bandTxt = (estLow > 0 && estHigh > 0)
      ? ` (${estLow.toLocaleString("tr-TR")} – ${estHigh.toLocaleString("tr-TR")} TL)`
      : "";
    return `<div class="mkt-badge ${mev.band}">${tag} (${sign}) • 🏆 <b>Tahmini: ${estMid.toLocaleString("tr-TR")} TL</b>${bandTxt}<br/><span style="font-size:10px;opacity:.88;">${pps} TL/m²${sqmLbl} • ${lbl}${mev.est_updated_at ? " • 🗓 " + esc(mev.est_updated_at) : ""}</span></div>`;
  }
  return `<div class="mkt-badge ${mev.band}">${tag} (${sign}) • <b>${pps} TL/m²${sqmLbl}</b> (${lbl}: ${bench} TL/m²)</div>`;
}

function renderPriceChangeBadge(pc, priceDate) {
  const parts = [];
  if (pc && pc.prev_price && pc.current_price && pc.prev_price !== pc.current_price) {
    const isDrop = pc.delta_pct < 0;
    const lbl = isDrop ? t("price_drop_lbl") : t("price_rise_lbl");
    const sign = pc.delta_pct > 0 ? `+${pc.delta_pct}%` : `${pc.delta_pct}%`;
    const cls = isDrop ? "deal" : "high";
    parts.push(
      `<div class="mkt-badge ${cls}">${lbl} (${sign}): ${Number(pc.prev_price).toLocaleString("tr-TR")} → <b>${Number(pc.current_price).toLocaleString("tr-TR")} TL</b>${pc.last_updated ? " • " + esc(pc.last_updated) : ""}</div>`
    );
  } else if (priceDate) {
    parts.push(`<div class="meta" style="font-size:11px;opacity:.8;">🗓 ${t("price_date_lbl")}: ${esc(priceDate)}</div>`);
  }
  return parts.join("");
}

