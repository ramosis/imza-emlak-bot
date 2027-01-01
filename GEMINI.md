# İmza GYO Emlak Botu — Proje Hafızası & Çalışma Kuralları

> Bu dosya `/compact` veya yeni sohbetlerde bağlam kaybını önlemek için proje özetini ve çalışma standartlarını tutar (asla gizli anahtar/token içermez).

## 1. İletişim ve İş Akışı Standartları
- **Önce Haritaya Bak & Sözleşmeyi Güncel Tut:** Yeni bir özellik veya hata incelemesinde binlerce satır kodu baştan taramak yerine önce [CONTRACTS.md](CONTRACTS.md) içindeki *"Modül & API Girdi/Çıktı Sözleşmeleri"* haritasına bak; bir modülün veya API ucunun girdi/çıktısını değiştirdiğinde `CONTRACTS.md`'yi de güncelle.
- **Önce Sadece Kodla & Yerelde Doğrula:** Kodlama + birim testleri (`python -m unittest discover -s tests`) + sözdizimi kontrollerini (`py_compile`, `node --check`) yerelde tamamla. Kullanıcı açıkça istemedikçe sunucuya (`docker compose up -d --build`) veya `git push` adımına geçmeden önce onay al (veya değişiklik özetini sun).
- **Her Seferinde "Sorun Neydi / Neyi Değiştirdin":** Yapılan her işten sonra kullanıcıya sade Türkçe ile önce kök sorunu, ardından hangi modülde neyin değiştirildiğini anlat.
- **`/compact` Hatırlatması:** Uzun görevler tamamlandığında bağlam büyüdüyse kullanıcıya veri kaybı olmadan `/compact` çalıştırabileceğini hatırlat; önemli mimari kararlar oluşursa `PLAN.md` ve bu dosyayı güncel tut.

## 2. Kritik Teknik Kurallar
- **Sıfır Disk (Zero-Disk) Medya:** Ham ve işlenmiş medya Telegram arşiv kanallarında (`telegram_file_id`) tutulur; sunucu diskinde kalıcı medya biriktirilmez.
- **Sahibinden Anti-Bot Kuralı (Korumalı Otomasyon):** `chrome-extension/` içinde kontrolsüz/sınırsız hızda istek atan döngüler eklenmez. Otomatik sayfa geçişi veya toplu çekim yalnızca **kullanıcının başlattığı korumalı modda** (`checkAntiBotGate` doğrulama algılama ile anında durma, rastgele bekleme/jitter, periyodik mola, sayfa/adet sınırı ve **`⏹ Durdur`** butonu) çalışır.
- **Kendi Ofis Hesabı Sızıntısı Koruması:** `content_extractor.js` mağaza adını yalnızca ilanın satıcı kutusundan okur (üst menü/header hariç tutulur); `Kimden: Sahibinden` ilanlarda kendi ofis adı (`İMZA GAYRİMENKUL YATIRIM OFİSİ`) temizlenir.
- **Bölge İzolasyonu & +%15 Esneklik:** `database.py` danışman bölge kilidi ve `services/normalizer.py` (+%15 bütçe esnekliği, Kütahya mahalle alias'ları) korunur.

## 3. Modüler Dosya Haritası
- **Canlı Sistem Haritası (Girdi/Çıktı Sözleşmeleri):** `CONTRACTS.md` (tüm ekranlar, API uçları, analiz modülleri, DB tabloları ve bot akışlarının sade Türkçe sözleşmesi)
- **Giriş & Orkestrasyon:** `run_all.py`, `office_bot.py`, `customer_bot.py`, `config.py`
- **Ofis Botu Modülleri (`office/`):** Ortak yardımcılar, sihirbazlar (`ConversationHandler`) ve callback yönlendiricileri (`portfolio`, `review`, `fsbo`, `admin`, `studio`).
- **Veritabanı (`database.py` + `db_parts/`):** SQLite şeması, portföy/medya, müşteri talepleri/FSBO CRM, inceleme havuzu senkronizasyonu, rehber/kara liste (`contacts`), yayın kuyruğu ve danışman yetkilendirme.
- **Servisler (`services/`):** `ingest_server.py` (cephe → `services/server/`: `common.py`, `routes_valuation.py`, `routes_listings.py`, `routes_fsbo.py`, `routes_crm.py`), `market_analytics.py` (cephe → `services/market/`: `sqm_and_rows.py`, `benchmarks.py`, `index_radar.py`, `valuation.py`), `walk_network.py`, `poi_service.py`, `normalizer.py`, `hook_extractor.py`, `locations.py`, `neighborhood_graph.py`, `media_generator.py`, `content_generator.py`, `archive.py`, `social_publisher.py`, `whatsapp_publisher.py`, `publish_worker.py`.
- **İstemciler:** `webapp/index.html` + `webapp/js/*` (Telegram Mini App), `webapp/map.html` + `webapp/js/map_*.js` (Değerleme Haritası `/harita`), `webapp/mimari.html` (`/mimari`), `chrome-extension/` (Manifest V3 eklenti).
- **Canlı Dağıtım (Gizli bilgi yok):** GCP `e2-micro` (`imzabot@34.74.169.214`, `~/imza-emlak-bot`, konteyner `imza-emlak-bot`), GitHub `ramosis/imza-emlak-bot` (`main`).
