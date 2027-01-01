# İmza GYO Emlak Sistemi — Okunabilir Sistem Haritası & Girdi/Çıktı Sözleşmeleri (`CONTRACTS.md`)

> **Amaç:** Bu belge hem **proje sahibinin (Selim)** sistemdeki her parçanın ne işe yaradığını sade Türkçe ile rahatça okuyabilmesi, hem de **yapay zekânın** binlerce satır kodu baştan okumadan hangi parçanın **hangi veriyi alıp ne ürettiğini** tek seferde görmesi için hazırlanmıştır.

---

## 1. Sistemin Kuşbakışı Akışı

```mermaid
flowchart LR
    EXT["🌐 Chrome Eklentisi<br/><sub>Sahibinden / Hepsiemlak<br/>tarama + popup</sub>"]
    APP["📱 Telegram Mini App (/app)<br/><sub>FSBO • Portföy • Talep •<br/>Rehber • Piyasa Radarı</sub>"]
    MAP["🗺 Değerleme Haritası (/harita)<br/><sub>Sokak yürüyüşü • Isı haritası •<br/>Net/Brüt ekspertiz</sub>"]
    BOTS["🤖 Telegram Botları<br/><sub>Ofis Botu & Müşteri Botu</sub>"]

    API["🚪 API & Web Sunucusu<br/><sub>services/ingest_server.py<br/>Port 8787</sub>"]
    ANALYTICS["📊 Değerleme & Zeka<br/><sub>market_analytics.py • walk_network.py<br/>poi_service.py • normalizer.py</sub>"]
    MEDIA["🎨 Medya & Yayın<br/><sub>media_generator.py • content_generator.py<br/>publish_worker.py</sub>"]
    DB[("💾 SQLite Veritabanı<br/><sub>emlak.db (17 Tablo)<br/>database.py + db_parts/*</sub>")]

    EXT -->|"İlan JSON (POST)"| API
    APP <-->|"Kartlar, Rehber, Filtre"| API
    MAP <-->|"Ekspertiz & Pinler"| API
    API <-->|"Sorgu / Kayıt"| DB
    API -->|"m² / Emsal / Harita"| ANALYTICS
    ANALYTICS --> DB
    API -->|"Görsel / Reels / Kuyruk"| MEDIA
    BOTS <--> DB
    BOTS --> MEDIA
    MEDIA -->|"Instagram / FB / TikTok / WA"| EXT_PUB["📣 Sosyal Kanallar"]
```

---

## 2. Sistemdeki "Programcıklar" (Modül Sözleşmeleri)

### Katman A — Kullanıcı Ekranları (İstemciler)

| Parça | Dosya | Ne İşe Yarar? | Ne Gönderir (Girdi)? | Ekranda Ne Gösterir (Çıktı)? |
| :--- | :--- | :--- | :--- | :--- |
| **Telegram Mini App** | `webapp/index.html` *(500 satır)* + `webapp/js/` (`core.js`, `fsbo.js`, `portfolio.js`, `crm.js`, `market.js`, `contacts.js`, `init.js`) | Danışmanın FSBO arama, portföy kart/liste, müşteri talepleri, rehber, piyasa radarı ve özet ekranı. | Telegram `initData` (veya API key), filtreler (`mahalle`, `oda`, `fiyat`, `Net/Brüt m²`, `min/max m²`), swipe aksiyonları. | Kaydırmalı ilan kartları, `FSBO` / `Ofis İlanı` ayrımlı rehber, eşleşen talepler, sunum modu. |
| **Hızlı Değerleme Haritası** | `webapp/map.html` *(414 satır)* + `webapp/js/` (`map_core.js`, `map_walk.js`, `map_layers.js`, `map_pois.js`, `map_valuation.js`) | Haritada nokta tıklayıp gerçek sokak yürüyüşü veya kuş uçuşu ile anlık ekspertiz ve ısı haritası üretir. | Koordinat (`lat, lng`), yarıçap (`100m–10km`), `Net/Brüt` modu, m², dönem, enflasyon seçimi, mülk tipi. | Hızlı Satış / Adil Piyasa / Liste Üst bandı, yürüyüş sokağı poligonu, yakın POI'ler, etiketli emsaller, kopyalanabilir WhatsApp özeti. |
| **Chrome Eklentisi** | `chrome-extension/` *(popup.js, background.js, content_extractor.js)* | Sahibinden/Hepsiemlak sayfalarından liste veya detay verisi toplar (konutta `Brüt/Net/Yaş/Site`, arsa/tarlada `İmar/Emsal-KAKS/Gabari/Tapu/Ada-Parsel`), mükerrer kontrolü ve kullanıcı başlatmalı korumalı liste tarama (`3/5/10/20 sf`) yapar. | Kullanıcının açtığı liste/detay sekmesi, API sunucu adresi ve `X-Api-Key`. | Eklenti popup'ında arşiv durumu, `GET /api/missing-detail-links` ile eksik linkler, tek tıkla sunucuya gönderim. |

---

### Katman B — Analiz, Harita ve Zeka Servisleri

| Modül | Sade Türkçe Görevi | İstedikleri (Girdi) | Verdikleri (Çıktı) |
| :--- | :--- | :--- | :--- |
| **`services/market/` + `market_analytics.py` (cephe)** | **Beyin / Ekspertiz Motoru:** 5 küçük modülden oluşur: `sqm_and_rows.py`, `benchmarks.py`, `index_radar.py`, `agency_scorecard.py`, `valuation.py`; `market_analytics.py` geriye dönük uyumlu cephedir. | `db`, koordinat/mahalle, `sqm`, `sqm_mode` (`net` / `gross` / `auto`), `distance_mode`, `inflation_mode`, `days`, `source`. | `valuate_property()` → 3 fiyat bandı, güven skoru, `comparables`, `nb_cells`, `all_map_points`; `compute_market_index()` → mahalle/yaş/müteahhit endeksleri; `compute_agency_scorecard()` → firma bazlı ilanda kalma süresi ve indirim analizi. |
| **↳ `extract_sqm_info()`** *(Net/Brüt kuralı)* | Konutlarda eksik Net veya Brüt varsa Kütahya katsayısı **`0.875`** ile çevirir; ticari (`Dükkan`, `Depo`) ve arsa/tarlayı bozmadan etiketler. | İlan sözlüğü (`net_sqm`, `gross_sqm`, `area_sqm`), `sqm_mode`, `property_type`. | `(efektif_m2, etiket)` → `net`, `est_net`, `gross`, `est_gross`, `land`, `area`. |
| **`services/walk_network.py`** | **Yerel Sokak Yürüyüş Ağı:** Kütahya Merkez/Yoncalı/OSB OSM sokak grafiğinden gerçek yürüme mesafesi ve isokron poligonu hesaplar. | Merkez `(lat, lng)`, `radius_m`, hedef pin listesi `(id, lat, lng)`. | `compute_walk_zone()` → ulaşılan sokak segmentleri, poligon GeoJSON, gerçek yürüme metreleri (`distances`). |
| **`services/poi_service.py`** | **Çevre Odakları (POI):** Kütahya okul, cami, hastane, eczane, park, karakol, market ve durak noktalarını döndürür ve yürüme mesafesini ölçer. | `(lat, lng)` + opsiyonel kategori filtresi + `walk_graph`. | `/api/pois` listesi ve seçilen noktaya en yakın 8 odak (`okul`, `cami`, `eczane`, vb. metre + `🚶`). |
| **`services/neighborhood_graph.py`** | **Mahalle Komşuluk & Talep Yayılım Ağı:** Danışmana kendi mahallesi bittiğinde hangi komşu mahalleye FSBO araması yapabileceğini skorlar. | Kaynak mahalle(ler), diğer danışmanların kilitli bölgeleri. | `recommend_fsbo_targets()` (öncelikli hedef mahalleler + nedenleri), `demand_spillover()`. |
| **`services/normalizer.py`** | **Veri Temizleyici:** Türkçe karakter normalizasyonu, mahalle alias birleştirme, mülk/işlem tipi, oda eşleştirme (`budget_ok` +%15), foto kalite filtresi. | Ham metinler, URL, fiyat, bütçe, foto URL listesi. | Standart mahalle adı, `property_type`, `listing_type`, `rooms`, temiz foto URL'leri, eksik alan listesi (`get_fsbo_missing_bits`). |
| **`services/hook_extractor.py`** | **İlan Kanca Okuyucu:** İlan başlık ve açıklamasından *"site içi, asansör, yerden ısıtma, sıfır, takas, acil, müteahhit adı"* etiketlerini yakalar. | İlan sözlüğü (`title`, `specs_text`, `description`, `builder_name`). | `{"in_site", "builder_name", "hooks", "keys"}` (öncelikli pazarlama/analiz çipleri). |
| **`services/locations.py` & `fsbo_scripts.py` & `i18n.py` & `formatting.py`** | Sahibinden Kütahya il/ilçe/mahalle ID haritası, FSBO arama script/durum etiketleri, Türkçe/Almanca (`tr`/`de`) çeviri ve Telegram kart biçimleme. | Ham bölge adı, durum kodu, dil (`tr`/`de`), mülk nesnesi. | Temiz Telegram HTML kartı, çevrilmiş klavye butonları, hatırlatma tarihi ISO string. |

---

### Katman C — API Kapıları (`services/ingest_server.py` cephe → `services/server/*` — Port `8787`)

> `ingest_server.py` (146 satır) istekleri şu alt modüllere yönlendirir: `common.py` (216 satır), `routes_valuation.py` (150 satır), `routes_listings.py` (605 satır), `routes_fsbo.py` (763 satır), `routes_crm.py` (298 satır). Tüm `/api/*` uçları `X-Telegram-Init-Data` veya `X-Api-Key` doğrulamasından geçer.

#### Okuma Uçları (`GET`)

| Uç Nokta | Kim Kullanır? | Aldığı Parametreler (Girdi) | Döndürdüğü Veri (Çıktı) | Dokunduğu Tablo / Motor |
| :--- | :--- | :--- | :--- | :--- |
| `/health` | Sağlık kontrolü | — | `{"ok": true, "service": "imza-ingest"}` | — |
| `/app` | Telegram Mini App | — | `webapp/index.html` sayfası | — |
| `/harita` (`/map`) | Tarayıcı Değerleme Paneli | — | `webapp/map.html` + `/harita-manifest.json` | — |
| `/mimari` (`/architecture`) | Sistem haritası (insan okuması) | — | `webapp/mimari.html` (bu belgenin etkileşimli hali; içerik değişince güncellenmeli) | — |
| `/media/prop/{id}` | Mini App / Sosyal Yayın | `property_media.id` | Görsel byte'ları (`image/jpeg`, disk yoksa Telegram arşivden proxy) | `property_media` |
| `/api/listings` | Mini App Portföy | `uid`, `status`, `q`, `listing_type`, `property_type`, `rooms`, `min_price`, `max_price`, `min_sqm`, `max_sqm`, `sqm_mode`, `client_mode`, `limit`, `offset` | Sayfalanmış portföy listesi (`sunum`da sahip telefonu gizli, ofiste `market_eval` + `price_change` ekli) | `properties`, `property_media`, `listing_price_history` |
| `/api/listings/{id}` & `/texts` | Portföy Detayı | `prop_id`, `lang` | Tam portföy + medya + yayın geçmişi veya sosyal medya metin paketi | `properties`, `publish_queue` |
| `/api/swipe-cards` | Mini App FSBO | `uid`, `tab`, `focus`, `nb`, `property_type`, `rooms`, `min_price`, `max_price`, `min_sqm`, `max_sqm`, `sqm_mode`, `q`, `limit`, `offset` | Bölge korumalı FSBO/Ofis kartları + eşleşen müşteri talepleri + telefon uyarı sayısı + `market_eval` | `fsbo_leads`, `client_requests`, `contacts`, `listing_price_history` |
| `/api/fsbo-recommendations` | FSBO Hedef Önerisi | `uid`, `source` | Komşu mahalle FSBO fırsat skorları ve talep taşması | `neighborhood_graph` |
| `/api/missing-detail-links` | Chrome Eklentisi | `uid`, `mode` (`fsbo` / `agency`) | Telefon/Net m²/konum/yaş eksiği bulunan ilan linkleri (max 60) | `fsbo_leads` |
| `/api/requests` & `/{id}/matches` | Müşteri Talepleri | `uid`, `req_id` | Aktif talepler veya bir talebe uyan portföy + FSBO eşleşmeleri | `client_requests`, `properties`, `fsbo_leads` |
| `/api/seller-leads` | Satıcı Formları | `uid` | Müşteri botundan gelen "Mülkümü Sat" başvuruları | `seller_leads` |
| `/api/office-overview` | Ofis Özeti | `uid` | KPI sayıları, yayın istatistikleri, foto görevleri ve 7 günlük danışman raporu | `properties`, `fsbo_leads`, `fsbo_activity_log`, `publish_queue` |
| `/api/market-index` | Piyasa Radarı | `uid`, `listing_type`, `property_type`, `age_bucket`, `in_site`, `rooms`, `sqm_mode`, `days`, `source` | Mahalle endeksleri, amortisman, bina yaşı eğrisi, müteahhit/özellik etkisi, harita pinleri | `market_analytics.compute_market_index` |
| `/api/agency-scorecard` | Piyasa Radarı (Firma Karnesi) | `uid`, `listing_type`, `property_type`, `sqm_mode`, `days`, `q`, `sort` (`count`/`drops`/`days`/`pps`), `min_listings` | Emlak ofisi bazlı aktif/kalkan ilan sayısı, ort./medyan ilanda kalma süresi, indirim/artış oranı, davranış rozeti | `market_analytics.compute_agency_scorecard` |
| `/api/valuate` | Değerleme Haritası | `uid`, `lat`, `lng`, `radius_m`, `neighborhood`, `listing_type`, `property_category`, `property_type`, `sqm`, `sqm_mode`, `rooms`, `age_bucket`, `in_site`, `area_band`, `land_zoning`, `land_deed`, `days`, `source`, `strict_radius`, `distance_mode`, `inflation_mode`, `inflation_monthly_pct` | 3 fiyat bandı, yürüyüş/kuş uçuşu emsaller (`comparables`), `sqm_summary`, ısı haritası hücreleri, POI'ler | `market_analytics.valuate_property` |
| `/api/pois` | Harita Çevre Odakları | `uid`, `cats` | Kütahya POI listesi ve kategori ikonları | `poi_service` |
| `/api/contacts` & `/detail` | Rehber Sekmesi | `uid`, `q`, `filter` (`all`, `fsbo`, `agency`, `multi`, `blacklist`, `owner`, `buyer`), `phone` | Rehber listesi (`fsbo_count` ve `agency_count` ayrı) veya tek telefonun tüm bağlı kayıtları | `contacts`, `fsbo_leads`, `properties`, `client_requests` |
| `/api/publish-stats` | Yayın Durumu | `uid` | Günlük WhatsApp kotası (50/gün), bekleyen/gönderilen iş sayıları | `publish_queue` |

#### Yazma & İşlem Uçları (`POST` / `PATCH`)

| Uç Nokta | İşlevi | İstenen JSON (Girdi) | Sonuç (Çıktı) |
| :--- | :--- | :--- | :--- |
| `POST /api/fsbo-ingest` *(ve `/api/review-listings`)* | Chrome eklentisinden ilan alır | Tek ilan veya ilan listesi (`url`, `title`, `price`, `gross_sqm`, `net_sqm`, `zoning_status`, `kaks_emsal`, `gabari`, `deed_status`, `ada_no`, `parsel_no`, `seller_type`, `lat/lng`, `phone`, `photos`...) | Kaydeder/günceller (`is_inactive` ise telefon yoksa `yayinda_degil` kapatır), rehbere işler, fiyat değişmişse `listing_price_history`'ye yazar, tahmin değerleri yeniler. |
| `POST /api/fsbo-check` | Toplu arşiv kontrolü | `items: [{url, external_id}]` | Her ilanın veritabanındaki mevcut durumunu (`var/yok/detay eksik`) döner. |
| `POST /api/swipe-action` | FSBO kart aksiyonu | `id`, `action` (`call`, `contacted`, `unreachable`, `recall_3d`, `recall_7d`, `recall_expire`, `agency`, `restore_fsbo`, `skip`, `blacklist`), `note`, `days` | FSBO durumunu/hatırlatmayı günceller; `agency` ise ofis arşivine + rehbere `agency` yazar; `blacklist` ise numarayı kara listeye alıp açık FSBO'ları kapatır. |
| `POST /api/listings` & `PATCH /api/listings/{id}` & `/delete` | Portföy ekle/düzenle/sil | Mülk alanları (`title`, `price`, `gross_sqm`, `net_sqm`, `neighborhood`, vb.) | Portföy oluşturur/günceller; admin siler, normal danışmanda silme talebi (`delete_requests`) açar. |
| `POST /api/listings/{id}/photos` & `DELETE /photos/{mid}` | Portföy foto yükleme | Base64 görsel + `room_label` | Telegram arşive yollar, `file_id` kaydeder (Zero-Disk). |
| `POST /api/listings/{id}/publish` & `/studio` | Yayın & Görsel Stüdyo | `platforms` veya `format` (`story`/`post`) + `theme` | Sosyal medya kuyruğuna ekler (`publish_queue`) veya markalı görseli Telegram'dan yollar. |
| `POST /api/contacts` & `/api/contacts/blacklist` | Rehber ekle & Kara liste | `phone`, `full_name`, `role_tag`, `notes` / `blacklisted`, `reason` | Kişiyi `contacts` tablosuna işler veya kara listeye alıp açık FSBO'ları otomatik kapatır. |
| `POST /api/territory-referral` | Bölge dışı danışman yönlendirme | `fsbo_id`, `note` | İlanın sorumlu bölge danışmanına Telegram'dan bilgi/ortak işlem bildirimi yollar. |
| `POST /api/requests`, `/close`, `/seller-leads/{id}/action` | Talep & Satıcı yönlendirme | Müşteri adı/bütçe/oda/`min_sqm`/`max_sqm`/`sqm_mode` veya `convert` / `close` | Yeni alıcı talebi açar/kapatır veya satıcı başvurusunu aktif portföye dönüştürür. |

---

### Katman D — Veritabanı Parçaları (`database.py` + `db_parts/`)

`database.py` tüm parçaları tek `Database` sınıfında toplar; veri `data/emlak.db` dosyasında **17 tabloda** tutulur:

| Mixin Dosyası | Sorumlu Olduğu İşler | Kullandığı Tablolar |
| :--- | :--- | :--- |
| `db_parts/schema.py` | Tablo oluşturma, göç (`migration`), reklamcı adı temizleme, fiyat geçmişi yazma/okuma | Tüm tablolar + `listing_price_history`, `location_id_map` |
| `db_parts/properties.py` | Portföy ekleme (`EML-100X`), güncelleme, arama (`list_properties`), silme talebi, foto görevleri | `properties`, `property_media`, `processed_media`, `delete_requests`, `photo_tasks` |
| `db_parts/review_ingest.py` | Eklentiden gelen ilanı eşleştirme (`upsert_fsbo_ingest`), eksik bilgi listesi (arsa/tarlada `imar/tapu` öncelikli), iki katmanlı konum çözümleme, bölge koruması | `fsbo_leads`, `review_listings`, `location_id_map`, `contacts` |
| `db_parts/fsbo_publish.py` | FSBO durum/hatırlatma güncellemeleri, telefon rolü senkronu, talep eşleştirme, 48 saat ihmal havuzu, sosyal yayın kuyruğu & 50/gün WhatsApp limiti | `fsbo_leads`, `publish_queue`, `client_requests`, `contacts` |
| `db_parts/contacts.py` | Tekil telefon rehberi (`normalize_phone_key`), **`fsbo_count` vs `agency_count`** ayrımı, kara liste & çoklu ilan tespiti | `contacts`, `fsbo_leads`, `properties`, `client_requests` |
| `db_parts/requests_agents.py` | Alıcı talepleri (`_matches` +%15 bütçe + `Net/Brüt min/max m²`), satıcı leads, danışman onay/yetki ve mahalle bölge ataması | `client_requests`, `seller_leads`, `agents` |
| `db_parts/music_analytics.py` | Reels müzik havuzu, uygulama ayarları (`app_settings`), haftalık danışman performans raporu | `music_tracks`, `app_settings`, `fsbo_activity_log` |

---

### Katman E — Telegram Botları, Arka Plan Döngüleri & Yayın

| Parça | Dosyalar | Ne Yapar? |
| :--- | :--- | :--- |
| **Ana Başlatıcı** | `run_all.py`, `config.py` | `.env` ayarlarını yükler; Ofis Botu, Müşteri Botu, API Sunucusu (`8787`), 10 dk'da bir FSBO hatırlatma/48s havuz döngüsü, 24 saatte bir DB yedeği, Pazartesi 09:00 raporu ve yayın işçisini aynı süreçte başlatır. |
| **Ofis Botu** | `office_bot.py` + `office/` (`ui.py`, `wizard_add_prop.py`, `wizard_media_edit.py`, `wizards_crm.py`, `cb_portfolio.py`, `cb_fsbo.py`, `cb_review.py`, `cb_studio.py`, `cb_admin.py`) | Danışmanların Telegram menüleri: adım adım portföy/talep ekleme, medya düzenleme, Stüdyo afiş/Reels üretimi, FSBO arama scriptleri, admin bölge atama ve onay akışları. |
| **Müşteri Botu** | `customer_bot.py` *(974 satır)* | Dış müşterilerin vitrini: aktif portföy gezme, **Fırsat Alarmı** (`client_requests`, `min/max m²` dahil), **Mülkümü Sat** (`seller_leads`) ve geri arama talebi. |
| **Medya & Yayın** | `services/media_generator.py`, `content_generator.py`, `archive.py`, `telegram_media.py`, `publish_worker.py`, `social_publisher.py`, `whatsapp_publisher.py` | Pillow + FFmpeg ile kapak/karusel/Reels video üretir (iş bitince diskten siler), TR/DE/EN metin paketi çıkarır ve `publish_queue` üzerinden Instagram, Facebook, TikTok ile WAHA WhatsApp kanalına yollar. |

---

## 3. Gelecek Modülerleştirme Adayları (Adım 2 İçin Referans)

İhtiyaç duyulduğunda sistemi daha küçük parçalara ayırmak için kalan büyük dosyalar *(not: `market_analytics.py` → `services/market/` ✅, `ingest_server.py` → `services/server/` ✅, `webapp/index.html` → `webapp/js/` ✅, `webapp/map.html` → `webapp/js/map_*.js` ✅ altına bölündü)*:
1. `services/media_generator.py` (**1.023 satır**) → kapak/karusel/video üreticileri
2. `customer_bot.py` (**974 satır**) → alıcı/satıcı bot akışları
