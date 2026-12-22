# İmza GYO Telegram Bot Sistemi — Yol Haritası (Plan)

## ✅ Tamamlananlar (Canlıda)
- **Ofis Botu (`@imzagyo_ofis_bot`) & Müşteri Botu (`@imzagyo_emlak_bot`)** ortak SQLite veritabanıyla aktif.
- **Konum Sistemi:** Varsayılan **Kütahya / Merkez** + Kütahya Merkez mahalleleri; Eskişehir, Bursa, Afyonkarahisar ve tüm ilçeleri + elle giriş.
- **Mülk Tipleri & Akıllı Anketler:**
  - `Daire`, `Villa`, `İşyeri` (oda/bölüm anketi + oda bazlı çekim & eleme)
  - `Arsa`, `Tarla` (oda/kat soruları atlanır, tapu/imar/altyapı anketi açılır)
- **Medya Yönetimi:** Oda oda çekim veya toplu/manuel galeri yükleme, sonradan fotoğraf/video ekleme, kapak seçme, oda etiketi değiştirme, silme.
- **İçerik & Reels Stüdyosu:** Instagram/WhatsApp/Portal metinleri, markalı Story (9:16) & Post (4:5), fotoğraf seç-sırala Reels, özel medya Reels, hızlı Reels.
- **Arşiv & Temizlik:**
  - `📥 İmza GYO | Ham Medya Arşivi` (`-1005851731529`)
  - `✨ İmza GYO | Hazır İçerik & Reels` (`-1005895650307`)
  - `🧹 Sohbeti Temizle` butonu.

---

## 📋 Planlananlar (Sıradaki Fazlar)

### 1. 📞 FSBO, Olumsuz Dönüş & Eski Müşteri Takip Aracı *(Ofis Botu CRM Modülü)*
- **Hızlı FSBO / İlan Linki Kaydı:** Danışmanlar Sahibinden/Hepsiemlak **ilan linkini** bota atıp mal sahibi adı, telefon, bölge, fiyat ve **ilan tarihi / bitiş süresini** (varsayılan 30 gün) kaydeder.
- **İlan Süresi Dolmaya Yakın Otomatik Hatırlatma:** İlanın süresi dolmadan 3–5 gün önce (ör. 25. günde) bot danışmana *"⏰ Bu ilanın süresi dolmak üzere, mal sahibini tekrar ara!"* bildirimi gönderir.
- **Olumsuz Dönüş & Eski Müşteri Yeniden Arama (Follow-up):**
  - Arama durumları: `Yeni`, `Ulaşılamadı`, `Tekrar Aranacak`, `Olumsuz (Kendim Satacağım)`, `Eski Müşteri / Beklemede`, `Randevu Alındı`, `Yetki / Portföye Dönüştü`.
  - Olumsuz dönenler veya eski müşteriler asla kaybolmaz; tek tıkla **"15 gün sonra / 30 gün sonra / 60 gün sonra tekrar yokla"** hatırlatması kurulur.
- **Hızlı İtiraz Karşılama & Görüşme Kartları:** *"Emlakçıyla çalışmıyorum"*, *"Komisyon vermek istemiyorum"*, *"Önce kendim deneyeceğim"* gibi klasik FSBO itirazlarına tek tıkla profesyonel konuşma kılavuzu.
- **Tek Tıkla Portföye Çevir:** Randevu/yetki alınan FSBO veya eski müşteri kaydını mevcut portföy ekleme akışına hazır bilgilerle aktarma.
- **Takip & Performans Özeti:** Bugün aranacaklar listesi + günlük/haftalık kaç kişi arandı, kaç randevu alındı, kaç portföy kazanıldı raporu.

### 2. 👥 Danışman Kayıt, Yetkilendirme & Ofis Kanalları
- **Yönetici (Admin) Telegram ID:** `9223865643` (uygulama aşamasında `.env` `AGENT_IDS` / Admin olarak tanımlanacak).
- **Danışman Self-Kayıt & Yönetici Onayı:** Yeni danışman `@imzagyo_ofis_bot`'a girip Ad Soyad + Telefon ile kayıt isteği gönderir; yöneticiye `✅ Onayla / ❌ Reddet` bildirimi düşer.
- **Yetki Yönetimi (`👥 Danışmanlar`):** Kimin erişimi olduğunu listeleme, ayrılan danışmanın yetkisini tek tıkla `🚫 Yetkiyi Kaldır` ile anında kapatma.
- **Ofis Kanal / İlan Grubu Entegrasyonu:** Onaylanan danışmanlara `📥 Ham Medya Arşivi`, `✨ Hazır İçerik & Reels` ve harici **Ofis İlan Kanalı/Grubu** davet linklerinin otomatik iletilmesi.
- **Danışman Bazlı Kayıt:** Her portföyün ve FSBO görüşmesinin hangi danışman tarafından eklendiğinin kaydedilmesi (isteğe göre sosyal medya/WhatsApp çıktısında ilgili danışmanın adı ve telefonu görünebilir).

### 3. ☁️ 7/24 Bulut Kurulumu & Yedekleme
- **GitHub & Sunucu Hazırlığı:** `.gitignore` (token ve veri koruması) + `Dockerfile`.
- **Oracle Cloud Always Free (7/24 Ücretsiz VPS)** kurulumu.
- **`💾 Veritabanını Telegram'a Yedekle`:** `emlak.db` dosyasını tek tıkla ve/veya her gece otomatik olarak özel Telegram arşiv kanalına yedekleme.
- Yerel test/kullanım için tek tıkla çalıştıran `baslat.bat` dosyası.

### 4. 🎯 Müşteri Talebi & Fırsat Alarmı Geliştirmeleri
- Hem Ofis Botu'ndaki **Müşteri Talebi Ekle** hem de Müşteri Botu'ndaki **Fırsat Alarmı** akışına butonlu **Mülk Tipi seçimi** (`Daire`, `Villa`, `Arsa`, `Tarla`, `İşyeri`, `Farketmez`) eklenmesi.
- **Bölge Seçimi:** İl / İlçe / Kütahya Merkez mahalleleri butonlu seçim (+ `Farketmez` ve elle giriş) olarak gelmesi.
- Otomatik eşleştirme motorunun mülk tipini, ili, ilçeyi ve mahalleyi birlikte kontrol etmesi (ör. arsa arayana daire bildirimi gitmemesi).
- **Açık Taleplerle Etkileşim & Yetkili Kapatma:**
  - `🎯 Açık Talepler` listesinde her talebin tıklanabilir detay kartı olarak açılması (not ekleme, o talebe uyan mevcut portföyleri tek tıkla listeleme).
  - **`✅ Talebi Kapat`** butonu — **sadece talebi oluşturan danışman veya Admin** tarafından kapatılabilmesi (her talepte `created_by` bilgisi tutulur).
- **Her Adımda `⬅️ Geri` ve `❌ İptal` Butonları (Genel UX):** Portföy ekleme, müşteri talebi, arama ve FSBO dahil tüm sihirbaz adımlarında `/iptal` yazmaya gerek kalmadan her mesajın altında `⬅️ Önceki Adım` ve `❌ İptal Et` butonlarının bulunması.
- **Pasif / Opsiyonlu / Satılan Portföy Yönetimi:** Portföy listesine durum filtreleri (`🟢 Aktif` | `🟡 Opsiyonlu` | `🔴 Satılan` | `⚪ Pasif` | `📋 Tümü`) eklenmesi; pasife alınan veya opsiyonlu portföylere istenildiği zaman ulaşılıp düzenlenebilmesi ve tek tıkla tekrar aktif yapılabilmesi.
- **Müşteri Botu Telefon Doğrulama & Satıcı Başvuru Detay Ekranı:** Müşteri Botu'nda geçersiz telefon girişlerini (`"yok"` vb.) engellemek için telefon format kontrolü + tek tıkla `📱 Numaramı Paylaş` butonu; Ofis Botu'nda hem Ana Menü'den hem `📊 Ofis Özeti` içinden **`🤝 Satıcı / Kiralayan Başvurularını Gör`** butonuyla tüm başvuru detaylarını (ad, tel, bölge, açıklama) inceleme, `✅ Arandı / Kapat` ve `➕ Portföye Çevir` aksiyonları.

### 5. 🌍 Çoklu Dil & Marka İnce Ayarları
- **Almanca ve İngilizce** sosyal medya metinleri ve Müşteri Botu dil seçimi.
- Ofis logosu (`assets/logo.png`), Reels arka plan müziği (`assets/music.mp3`), ofis telefonu/web adresi ekleme.
