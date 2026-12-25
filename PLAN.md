# İmza GYO Telegram Bot Sistemi — Yol Haritası (Plan)

## ✅ Tamamlananlar
- **Çift Bot Mimarisi:** Ofis Botu (`@imzagyo_ofis_bot`) & Müşteri Botu (`@imzagyo_emlak_bot`), ortak SQLite veritabanı (`data/emlak.db`).
- **Konum Sistemi:** Varsayılan **Kütahya / Merkez** + sayfalanmış Kütahya Merkez mahalleleri; Eskişehir, Bursa, Afyonkarahisar ve tüm ilçeleri + elle giriş.
- **Mülk Tipleri & Akıllı Saha Anketleri:**
  - `Daire`, `Villa`, `İşyeri` (oda/bölüm anketi + oda bazlı fotoğraf çekimi & eleme).
  - `Arsa`, `Tarla` (oda/kat soruları atlanır; tapu/imar/altyapı anketi açılır).
- **Medya Yönetimi & Sıfır Disk (Zero-Disk) Telegram Arşivi:**
  - Oda oda çekim veya toplu/manuel galeri yükleme, sonradan fotoğraf/video ekleme, `⭐ Kapak Yap` (tüm listeleme/albümlerde kapak en başta), oda etiketi değiştirme, silme ve albüm gönderimi.
  - Tüm ham fotoğraflar/videolar `📥 İmza GYO | Ham Medya Arşivi` (`-1005851731529`) kanalında, tüm işlenmiş Story/Post/Karusel/Reels çıktıları `✨ İmza GYO | Hazır İçerik & Reels` (`-1005895650307`) kanalında `telegram_file_id` ile saklanır (sunucu diskinde kalıcı medya tutulmaz).
  - `🧹 Sohbeti Temizle` butonu.
- **Tasarım & Reels Stüdyosu (Editoryal Lüks):**
  - 3 tema: `🏛 Editoryal Lüks`, `🤍 Minimalist Mimari`, `🎯 Kurumsal Yatırım`.
  - Markalı **Story (9:16)**, **Post (4:5)**, **Karusel** (kapak + temiz oda slaytları + marka kapanış), **`🏆 SATILDI / KİRALANDI`** kartı.
  - FFmpeg `xfade` yumuşak geçişli ve zoom efektli **Reels Stüdyosu** (tema seçici, fotoğraf seç & sırala, özel medya, hızlı Reels).
- **EİDS & Mevzuat Uyumu:** Instagram/WhatsApp/Portal metinlerinde yetki belgesi no (`OFFICE_AUTH_NO`), `EİDS / İlan No` ve doğrulanmış ilan linki desteği + eksik EİDS uyarısı.
- **FSBO, Olumsuz Dönüş & Eski Müşteri CRM:**
  - Sahibinden/Hepsiemlak ilan linki veya bölge kaydı, arama durumları, otomatik hatırlatma döngüsü (25. gün vb.), itiraz karşılama kartları.
  - Satıcı başvurularından ve FSBO kayıtlarından **`➕ Portföye Çevir`** ile tek tıkla ön doldurulmuş portföy akışı.
- **Danışman Yetkilendirme & Yönetici Kontrolleri:**
  - Admin (`9223865643`) onaylı danışman self-kayıt (`👥 Danışman Yönetimi`), yetki açma/kapatma ve onaylandığında arşiv kanalları davet linklerinin otomatik gönderilmesi.
  - **Admin Onaylı Portföy Silme:** Admin doğrudan silebilir; danışmanlar gerekçeli silme talebi gönderir, Admin `Sil` / `Pasife Al` / `Reddet` kararı verir.
- **Müşteri Talebi, Eşleştirme & Düzenleme:**
  - Mülk tipi + bölge seçimli Fırsat Alarmı ve Ofis müşteri talepleri, çift yönlü eşleştirme, creator/admin kapatma yetkisi.
  - Durum filtreli portföyler (`Aktif`, `Opsiyonlu`, `Satılan`, `Pasif`, `Tümü`).
  - Müşteri botunda telefon format doğrulama + tek tıkla `📱 Telefon Numaramı Paylaş`; Ofis botunda satıcı başvuru detay ekranı.
  - **Genişletilmiş Düzenleme:** Fiyat, başlık, özellikler, açıklama, gizli mal sahibi/iç not, EİDS kodu, ilan linki ve **📍 Konum Pin** (müşterilere gizli, ofis kartında Google Haritalar linki).
  - **📉 Fiyat Düştü Alarmı:** Fiyat düşürüldüğünde eşleşen Müşteri Botu abonelerine otomatik fırsat bildirimi.
  - Portföy ekleme sihirbazının tüm adımlarında `❌ İptal Et` butonu.
- **Yedekleme & Kaynak Kod Yönetimi:**
  - Tek tıkla `💾 Veritabanını Telegram'a Yedekle` + her 24 saatte bir otomatik `emlak.db` arşiv yedeği.
  - Özel GitHub deposu (`ramosis/imza-emlak-bot`), `Dockerfile`, `docker-compose.yml`, `deploy_vm.sh`, `baslat.bat`.
- **7/24 Bulut Sunucu (Canlıda):**
  - Google Cloud Always Free `e2-micro` (`imza-bot-vm`, `us-east1-b`, Ubuntu 24.04 LTS, 30 GB Standard disk, 2 GB swap) üzerinde sıfır-disk Docker dağıtımı aktif.
  - Aylık bütçe uyarısı (`imza-free-guard`, `₺1,00` TRY — %50/%90/%100 e-posta bildirimi) aktif.
- **Resmi İmza GYO Logosu (Çift Tema):**
  - Şeffaf `assets/logo.png` (koyu tema / fotoğraf üstü) ve `assets/logo_dark.png` (krem/açık tema) oluşturuldu; Story, Post, Karusel, Outro ve `SATILDI / KİRALANDI` kartlarına otomatik eklenir.
- **Telegram Mini App & Tam CRUD + FSBO Odaklanma:**
  - `X-Telegram-Init-Data` HMAC-SHA256 doğrulaması ve Cloudflare HTTPS tüneli.
  - FSBO kartları (çoklu fotoğraf galerisi, mahalle/odaklanma filtreleri, `Görüşüldü / Ulaşılamadı / 3 Gün / 1 Hafta / Yayından Kalkınca` notlu takip, `Ofis Arşivi`).
  - Tam portföy yönetimi (`GET/POST/PATCH /api/listings`, fotoğraf yükleme ve `GET /media/prop/{id}` public HTTPS medya proxy).
- **Veri Normalizasyonu & Akıllı Eşleştirme (+%15 Bütçe Esnekliği):**
  - `services/normalizer.py`: Kütahya mahalle alias sözlüğü, mülk tipi çıkarımı (`Villa`, `Arsa`, `Tarla`, `İş Yeri`, vb.), `1+0/Stüdyo`–`5+` oda standardizasyonu.
  - FSBO ↔ Açık Müşteri Talebi eşleştirmesi ve portföy/FSBO eşleştirmelerinde ortak **+%15 fiyat esnekliği**.
- **Otomatik Sosyal Medya & WhatsApp Kanal Yayın Kuyruğu:**
  - `services/social_publisher.py` (Instagram, Facebook, TikTok), `services/whatsapp_publisher.py` (yalnızca `@newsletter` kanalı, DB tabanlı günlük 50 limit), `publish_queue` + `services/publish_worker.py`.
- **Modüler Mimari & Kalıcı Çalışma Kuralları (`GEMINI.md`):**
  - `office_bot.py` → `office/` (`ui`, `wizard_add_prop`, `wizard_media_edit`, `wizards_crm`, `cb_portfolio`, `cb_review`, `cb_fsbo`, `cb_admin`, `cb_studio`); `database.py` → `db_parts/` (`schema`, `properties`, `requests_agents`, `fsbo_publish`, `review_ingest`).
  - `GEMINI.md` ile `/compact` ve yeni sohbetlerde sıfır-disk, anti-bot, önce-yerel-test ve raporlama standartları kalıcı hale getirildi.

---

## 📋 Gelecek İyileştirmeler (Opsiyonel)
- **Harici API Anahtarları & Kalıcı Alan Adı:** `.env` içine `IG_*`, `FB_*`, `TIKTOK_*`, `WAHA_*` bilgilerinin girilmesi ve opsiyonel kalıcı S3/R2 bucket veya sabit alan adı bağlantısı.
- **Çoklu Dil Desteği:** Almanca ve İngilizce sosyal medya metinleri ile Müşteri Botu dil seçimi.
- **Kurumsal Marka İnce Ayarları:** Reels arka plan müziği (`assets/music.mp3`) ve `.env` üzerinde gerçek `OFFICE_AUTH_NO` tanımlaması.
- **Haftalık Ofis Performans Raporu:** Danışman bazlı arama, randevu, portföy kazanım ve satış özetleri.
