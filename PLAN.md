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

---

## 📋 Gelecek İyileştirmeler (Opsiyonel)
- **7/24 Bulut Sunucu (Google Cloud Always Free `e2-micro`):** `imza-bot-vm` üzerinde sıfır-disk Docker dağıtımı (devam ediyor).
- **Otomatik Sosyal Medya Yayınlama (Make.com / n8n):** Telegram hazır içerik kanalından Instagram / Facebook / TikTok paylaşım otomasyonu (API izinleri/Meta işletme hesabı bağlantısı sonrası).
- **Çoklu Dil Desteği:** Almanca ve İngilizce sosyal medya metinleri ile Müşteri Botu dil seçimi.
- **Kurumsal Marka İnce Ayarları:** Özel ofis logosu (`assets/logo.png`), Reels arka plan müziği (`assets/music.mp3`) ve `.env` üzerinde gerçek `OFFICE_AUTH_NO` tanımlaması.
- **Haftalık Ofis Performans Raporu:** Danışman bazlı arama, randevu, portföy kazanım ve satış özetleri.
