from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging

from telegram import MenuButtonWebApp, WebAppInfo
from telegram.constants import ParseMode

from config import DB_PATH, settings
from customer_bot import build_customer_app
from database import db
from office_bot import _get_mini_app_url, build_office_app
from services.formatting import format_price
from services.fsbo_scripts import FSBO_STATUS_LABELS
from services.ingest_server import start_ingest_server
from services.publish_worker import publish_worker_loop
from office.ui import _lang_for, format_weekly_report_html

logging.basicConfig(
    format="%(asctime)s [RUNNER] %(levelname)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


async def _fsbo_reminder_loop(office_app) -> None:
    """Her 10 dakikada bir zamanı gelen FSBO / eski müşteri hatırlatmalarını gönderir."""
    while True:
        try:
            due_leads = db.get_due_fsbo_reminders()
            for lead in due_leads:
                region_owner = db.find_region_owner(lead.get("district") or "")
                target_id = (
                    int(lead.get("assigned_to") or 0)
                    or region_owner
                    or lead.get("created_by")
                    or (settings.admin_ids[0] if settings.admin_ids else 0)
                )
                if not target_id:
                    continue
                msg = (
                    "⏰ <b>FSBO / GERİ ARAMA HATIRLATMASI!</b>\n\n"
                    f"👤 <b>{lead['owner_name']}</b>\n"
                    f"📞 {lead['phone'] or '-'}\n"
                    f"🏠 {lead['property_type']} | 💰 {format_price(lead['price']) if lead['price'] else '-'}\n"
                    f"📊 Durum: {FSBO_STATUS_LABELS.get(lead['status'], lead['status'])}\n"
                    + (f"🔗 {lead['listing_url']}" if lead.get("listing_url") else f"📍 {lead.get('district', '')}")
                )
                try:
                    await office_app.bot.send_message(
                        chat_id=int(target_id), text=msg, parse_mode=ParseMode.HTML
                    )
                    db.mark_fsbo_reminded(lead["id"])
                except Exception as exc:
                    logger.warning("FSBO hatırlatması gönderilemedi (id=%s): %s", lead["id"], exc)

            # 48 saatten fazla ihmal edilen atanmış FSBO görevlerini ortak havuza düşür
            cutoff = (datetime.now() - timedelta(hours=48)).isoformat(timespec="seconds")
            released = db.release_neglected_fsbo_leads(cutoff)
            for lead in released:
                prev_uid = int(lead.get("assigned_to") or 0)
                if prev_uid:
                    try:
                        await office_app.bot.send_message(
                            chat_id=prev_uid,
                            text=(
                                f"⚠️ <b>FSBO Görevi Havuza Düştü (#{lead['id']})</b>\n\n"
                                f"<b>{lead['owner_name']}</b> kaydı son arama tarihinden 48 saat geçmesine rağmen "
                                "işlem yapılmadığı için ortak ofis havuzuna aktarıldı."
                            ),
                            parse_mode=ParseMode.HTML,
                        )
                    except Exception:
                        pass
                for aid in db.get_approved_agent_ids():
                    if aid == prev_uid:
                        continue
                    try:
                        await office_app.bot.send_message(
                            chat_id=aid,
                            text=(
                                f"🔓 <b>Ortak Havuza Düşen FSBO Görevi (#{lead['id']})</b>\n\n"
                                f"👤 {lead['owner_name']} | 📍 {lead.get('district') or '-'}\n"
                                "<i>FSBO & Takip CRM menüsünden üstlenebilirsiniz.</i>"
                            ),
                            parse_mode=ParseMode.HTML,
                        )
                    except Exception:
                        pass
        except Exception as exc:
            logger.warning("FSBO hatırlatma döngüsü hatası: %s", exc)
        await asyncio.sleep(600)


async def _daily_db_backup_loop(office_app) -> None:
    """Her 24 saatte bir emlak.db veritabanını Ham Medya Arşiv Kanalına yedekler."""
    while True:
        await asyncio.sleep(86400)
        try:
            channel_id = settings.raw_archive_channel_id
            if not channel_id or not DB_PATH.exists():
                continue
            caption = f"💾 <b>{settings.office_name} — Günlük Otomatik Veritabanı Yedeği (emlak.db)</b>"
            await office_app.bot.send_document(
                chat_id=channel_id,
                document=DB_PATH.read_bytes(),
                filename="emlak.db",
                caption=caption,
                parse_mode=ParseMode.HTML,
            )
            logger.info("Günlük DB yedeği arşiv kanalına gönderildi.")
        except Exception as exc:
            logger.warning("Günlük DB yedekleme hatası: %s", exc)


async def _weekly_report_loop(office_app) -> None:
    """Her Pazartesi 09:00 sonrası haftalık ofis & danışman performans raporunu yöneticilere yollar."""
    while True:
        try:
            now = datetime.now()
            if now.weekday() == 0 and now.hour >= 9:
                week_key = now.strftime("%Y-W%W")
                last_sent = db.get_app_setting("last_weekly_report_week", "")
                if last_sent != week_key and settings.admin_ids:
                    try:
                        from services.market_analytics import refresh_all_fsbo_valuations

                        ref_cnt = refresh_all_fsbo_valuations(db)
                        logger.info("Haftalık FSBO tahmini değer güncellemesi tamamlandı (%s kayıt).", ref_cnt)
                    except Exception as exc:
                        logger.warning("Haftalık FSBO tahmini değer güncellemesi hatası: %s", exc)
                    rep = db.get_weekly_performance(days=7)
                    for aid in settings.admin_ids:
                        try:
                            await office_app.bot.send_message(
                                chat_id=aid,
                                text=format_weekly_report_html(rep, lang=_lang_for(aid)),
                                parse_mode=ParseMode.HTML,
                            )
                        except Exception as exc:
                            logger.warning("Haftalık rapor gönderilemedi (%s): %s", aid, exc)
                    db.set_app_setting("last_weekly_report_week", week_key)
        except Exception as exc:
            logger.exception("Haftalık rapor döngüsü hatası: %s", exc)
        await asyncio.sleep(1800)


async def main() -> None:
    apps = []
    office_app = None

    if settings.office_bot_token and "BURAYA_" not in settings.office_bot_token:
        office_app = build_office_app()
        apps.append(("Ofis Botu", office_app))
    else:
        logger.warning("OFFICE_BOT_TOKEN ayarlı değil; Ofis Botu başlatılmadı.")

    if settings.customer_bot_token and "BURAYA_" not in settings.customer_bot_token:
        apps.append(("Müşteri Botu", build_customer_app()))
    else:
        logger.warning("CUSTOMER_BOT_TOKEN ayarlı değil; Müşteri Botu başlatılmadı.")

    if not apps:
        logger.error("Hiçbir bot token'ı tanımlı değil! Lütfen .env dosyasını doldurun.")
        return

    for name, app in apps:
        await app.initialize()
        await app.start()
        await app.updater.start_polling()
        logger.info("%s çalışıyor!", name)

    if office_app:
        try:
            default_mini = _get_mini_app_url(settings.admin_ids[0] if settings.admin_ids else 0)
            if default_mini:
                await office_app.bot.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(text="📱 Mini App", web_app=WebAppInfo(url=default_mini))
                )
        except Exception as exc:
            logger.debug("Menü butonu ayarlanamadı: %s", exc)

    reminder_task = asyncio.create_task(_fsbo_reminder_loop(office_app)) if office_app else None
    backup_task = asyncio.create_task(_daily_db_backup_loop(office_app)) if office_app else None
    publish_task = asyncio.create_task(publish_worker_loop()) if office_app else None
    weekly_task = asyncio.create_task(_weekly_report_loop(office_app)) if office_app else None
    ingest_srv = start_ingest_server(office_app, asyncio.get_running_loop()) if office_app else None

    try:
        await asyncio.Event().wait()
    finally:
        if ingest_srv:
            ingest_srv.shutdown()
        if reminder_task:
            reminder_task.cancel()
        if backup_task:
            backup_task.cancel()
        if publish_task:
            publish_task.cancel()
        if weekly_task:
            weekly_task.cancel()
        for name, app in apps:
            logger.info("%s durduruluyor...", name)
            await app.updater.stop()
            await app.stop()
            await app.shutdown()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
