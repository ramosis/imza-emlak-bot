# Emlak Ofisi Telegram Bot Sistemi (Ofis + Müşteri)

İki Telegram botunun tek bir ortak veritabanı üzerinden çalıştığı, danışmanlar için otomatik **Instagram Story/Post görseli**, **Reels videosu** ve **sosyal medya metinleri** üreten emlak otomasyonu.

## 1. Bot Token'larını Alma (2 dakika)
1. Telegram'da `@BotFather` botunu açın.
2. `/newbot` yazarak önce **Ofis Botu** oluşturun, verilen token'ı kopyalayın.
3. İsterseniz aynı şekilde ikinci bir `/newbot` ile **Müşteri Botu** oluşturun.
4. Proje klasöründeki `.env` dosyasını açıp `OFFICE_BOT_TOKEN`, `CUSTOMER_BOT_TOKEN` ve ofis bilgilerinizi doldurun.
5. (Opsiyonel) Ofis logonuzu `assets/logo.png`, Reels arka plan müziğinizi `assets/music.mp3` olarak klasöre koyabilirsiniz.

## 2. Çalıştırma
PowerShell'de proje klasörüne girip tek komutla iki botu birden başlatın:
```powershell
.\.venv\Scripts\python.exe run_all.py
```
Sadece tek botu çalıştırmak isterseniz:
```powershell
.\.venv\Scripts\python.exe office_bot.py
```

## 3. Danışman Yetkilendirmesi
Ofis Botu'nda `/id` komutunu gönderin; ekranda çıkan Telegram ID'nizi `.env` dosyasındaki `AGENT_IDS=` alanına yazıp botu yeniden başlatın.
