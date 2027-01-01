from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, KeyboardButton, MenuButtonWebApp, ReplyKeyboardMarkup, Update, WebAppInfo
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from config import DB_PATH, MEDIA_DIR, settings, update_env_var
from database import db
from services.archive import (
    archive_processed_media,
    archive_raw_media,
    send_processed_from_archive,
    send_raw_from_archive,
)
from services.content_generator import generate_social_pack
from services.formatting import format_price, format_property_card, listing_label, parse_price
from services.fsbo_scripts import FSBO_STATUS_LABELS, OBJECTION_CARDS, reminder_iso_from_days
from services.i18n import matches_reply_btn, reply_btn_regex, ui_t
from services.ingest_server import (
    _get_item_photo_urls,
    build_review_channel_caption,
    extract_portal_and_id,
    guess_title_from_url,
    normalize_listing_url,
    post_review_item_to_channel,
)
from services.locations import (
    CITIES,
    DEFAULT_CITY,
    DEFAULT_DISTRICT,
    DISTRICTS_BY_CITY,
    KUTAHYA_MERKEZ_NEIGHBORHOODS,
)
from services.media_generator import (
    DEFAULT_THEME,
    THEMES,
    generate_branded_image,
    generate_carousel,
    generate_reels_from_photos,
    generate_reels_from_video,
    generate_sold_card,
)
from services.notifier import notify_admins, notify_matching_customers, notify_price_drop_customers
from services.telegram_media import cleanup_paths, download_media_to_temp, has_media_source

logger = logging.getLogger(__name__)

from office.cb_admin import handle_admin_callbacks
from office.cb_fsbo import handle_fsbo_callbacks
from office.cb_portfolio import handle_portfolio_callbacks
from office.cb_review import handle_review_callbacks
from office.cb_studio import handle_studio_callbacks
from office.ui import (
    ADD_MORE_MEDIA,
    ASSIGN_REGIONS_TEXT,
    AUTH_NO_INPUT,
    CUSTOM_REELS_MEDIA,
    EDIT_PROP_VALUE,
    F_OWNER,
    F_PHONE,
    F_PRICE,
    F_PTYPE,
    F_REMINDER,
    F_STATUS,
    F_URL_OR_DIST,
    MUSIC_UPLOAD,
    P_AREA,
    P_CITY,
    P_DISTRICT,
    P_FLOOR,
    P_LISTING_TYPE,
    P_MEDIA,
    P_NEIGHBORHOOD,
    P_OWNER,
    P_PRICE,
    P_PROP_TYPE,
    P_ROOMS,
    P_SURVEY,
    P_TITLE,
    REG_NAME,
    REG_PHONE,
    R_LISTING_TYPE,
    R_LOCATION,
    R_MAX_PRICE,
    R_NAME,
    R_PHONE,
    R_PROP_TYPE,
    R_ROOMS,
    R_SQM,
    SEARCH_QUERY,
    _get_mini_app_url,
    _is_authorized,
    _kb_for,
    _lang_for,
    _main_menu_keyboard,
    _track_incoming_middleware,
    cancel_conv,
    cmd_id,
    cmd_publish_stats,
    cmd_set_auth_no,
    cmd_start,
    cmd_weekly_report,
    handle_channel_bind,
    load_runtime_settings,
    wiz_back,
)
from office.wizard_add_prop import (
    add_prop_area,
    add_prop_choose_mode,
    add_prop_city_cb,
    add_prop_city_text,
    add_prop_district_cb,
    add_prop_district_text,
    add_prop_finish,
    add_prop_floor,
    add_prop_listing_type,
    add_prop_neighborhood_cb,
    add_prop_neighborhood_text,
    add_prop_owner,
    add_prop_price,
    add_prop_receive_media,
    add_prop_room_nav,
    add_prop_rooms_cb,
    add_prop_rooms_text,
    add_prop_shot_action,
    add_prop_start,
    add_prop_survey_done,
    add_prop_survey_toggle,
    add_prop_title_auto,
    add_prop_title_text,
    add_prop_type,
)
from office.wizard_media_edit import (
    add_more_media_done,
    add_more_media_receive,
    add_more_media_start,
    convert_lead_to_prop_start,
    custom_reels_go,
    custom_reels_receive,
    custom_reels_start,
    edit_prop_location,
    edit_prop_save,
    edit_prop_start,
)
from office.wizards_crm import (
    add_req_listing_type,
    add_req_location_cb,
    add_req_location_text,
    add_req_name,
    add_req_phone,
    add_req_price,
    add_req_prop_type,
    add_req_rooms,
    add_req_sqm,
    add_req_start,
    adm_auth_no_save,
    adm_auth_no_start,
    adm_music_up_save,
    adm_music_up_start,
    adm_regions_txt_save,
    adm_regions_txt_start,
    fsbo_add_start,
    fsbo_finish,
    fsbo_owner,
    fsbo_phone,
    fsbo_price,
    fsbo_ptype,
    fsbo_status,
    fsbo_url_or_dist,
    reg_name,
    reg_phone,
    reg_start,
    search_execute,
    search_start,
)

async def handle_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not _is_authorized(query.from_user.id):
        return
    await query.answer()
    data = query.data or ""
    for handler in (
        handle_portfolio_callbacks,
        handle_review_callbacks,
        handle_fsbo_callbacks,
        handle_admin_callbacks,
        handle_studio_callbacks,
    ):
        if await handler(query, data, update, context):
            return


async def handle_quick_url(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Sohbete doğrudan yapıştırılan veya paylaşılan Sahibinden/Hepsiemlak linklerini yakalar."""
    if not update.message or not update.message.text or not update.effective_user:
        return
    uid = update.effective_user.id
    if not _is_authorized(uid):
        return
    lang = _lang_for(uid)
    txt = update.message.text.strip()
    if matches_reply_btn(txt, "🏠 Ana Menü"):
        await cmd_start(update, context)
        return
    if matches_reply_btn(txt, "➕ Portföy Ekle"):
        await add_prop_start(update, context)
        return
    if matches_reply_btn(txt, "📋 Portföyler"):
        props = db.list_properties(status="aktif", limit=15)
        btns = [
            [
                InlineKeyboardButton(
                    f"{p['code']} | {p['district']} {p['rooms'] or p['property_type']} | {format_price(p['price'])}",
                    callback_data=f"prop:view:{p['id']}",
                )
            ]
            for p in props
        ]
        btns.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")])
        await update.message.reply_text(
            ui_t(lang, f"📋 <b>🟢 Aktif Portföyler ({len(props)})</b>", f"📋 <b>🟢 Aktive Objekte ({len(props)})</b>"),
            reply_markup=_kb_for(uid, InlineKeyboardMarkup(btns)),
            parse_mode=ParseMode.HTML,
        )
        return
    if matches_reply_btn(txt, "📞 FSBO") or txt == "🏘 Mahalle FSBO":
        rows = [
            [InlineKeyboardButton("🆕 İncelenmemiş FSBO'lar", callback_data="fsbo:unreviewed")],
            [InlineKeyboardButton("🏘 Mahalle Mahalle Ara", callback_data="fsbo:nb_list")],
            [
                InlineKeyboardButton("⏰ Bugün Aranacaklar", callback_data="fsbo:due"),
                InlineKeyboardButton("📋 Tümü", callback_data="fsbo:all"),
            ],
        ]
        mini_url = _get_mini_app_url(uid)
        if mini_url:
            rows.insert(0, [InlineKeyboardButton("🚀 Mini App: FSBO Kartları", web_app=WebAppInfo(url=mini_url))])
        kb = _kb_for(uid, InlineKeyboardMarkup(rows))
        await update.message.reply_text(
            ui_t(
                lang,
                "📞 <b>FSBO Arama & Takip</b>\n\n"
                "• İncelenmemiş ilanlar doğrudan FSBO havuzuna düşer.\n"
                "• Telefon/fotoğraf açtıkça eklentiden otomatik güncellenir.",
                "📞 <b>FSBO-Akquise & Wiedervorlage</b>\n\n"
                "• Ungeprüfte Inserate landen direkt im FSBO-Pool.\n"
                "• Telefonnummer & Fotos werden über die Chrome-Erweiterung automatisch ergänzt.",
            ),
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return
    if matches_reply_btn(txt, "📸 Foto Görevleri") or txt == "📸 Fotoğraf Görevleri":
        tasks = db.list_photo_tasks(uid)
        if not tasks:
            await update.message.reply_text(
                ui_t(lang, "✅ Bekleyen fotoğraf ekleme görevi yok!", "✅ Keine offenen Foto-Aufgaben!"),
                reply_markup=_main_menu_keyboard(uid),
            )
            return
        rows = [
            [InlineKeyboardButton(f"📸 {t['property_code']} — {t['property_title'][:28]}", callback_data=f"prop:view:{t['property_id']}")]
            for t in tasks[:20]
        ]
        await update.message.reply_text(
            ui_t(lang, f"📸 <b>Fotoğraf Bekleyen Portföyler ({len(tasks)})</b>", f"📸 <b>Objekte ohne Fotos ({len(tasks)})</b>"),
            reply_markup=_kb_for(uid, InlineKeyboardMarkup(rows)),
            parse_mode=ParseMode.HTML,
        )
        return
    low = txt.lower()
    if not ("sahibinden.com" in low or "hepsiemlak.com" in low):
        return
    import re as _re
    m = _re.search(r"https?://[^\s]+", txt)
    if not m:
        return
    norm_url = normalize_listing_url(m.group(0))
    if not norm_url:
        return
    portal, ext_id = extract_portal_and_id(norm_url)
    item, created = db.upsert_fsbo_ingest(
        {
            "url": norm_url,
            "portal": portal,
            "external_id": ext_id,
            "title": guess_title_from_url(norm_url),
            "added_by": uid,
        }
    )
    tag = (
        ui_t(lang, "🆕 <b>FSBO Kaydı Eklendi!</b>", "🆕 <b>FSBO-Eintrag hinzugefügt!</b>")
        if created
        else ui_t(lang, "ℹ️ <b>Bu ilan zaten FSBO havuzunda kayıtlı:</b>", "ℹ️ <b>Dieses Inserat ist bereits im FSBO-Pool:</b>")
    )
    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📞 FSBO Kartını Aç", callback_data=f"fsbo:view:{item['id']}")],
                [
                    InlineKeyboardButton("⏰ +25 Gün Hatırlat", callback_data=f"fsbo:rem:{item['id']}:25"),
                    InlineKeyboardButton("➕ Portföye Çevir", callback_data=f"convert:fsbo:{item['id']}"),
                ],
            ]
        ),
    )
    if created and settings.review_channel_id and not db.is_agency_item(item):
        await post_review_item_to_channel(context.bot, item)
    await update.message.reply_text(
        f"{tag}\n\n📌 <b>{item.get('title') or item['owner_name']}</b>\n🔗 {item['listing_url']}",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )




def build_office_app() -> Application:
    if not settings.office_bot_token or "BURAYA_" in settings.office_bot_token:
        raise RuntimeError("OFFICE_BOT_TOKEN .env dosyasında tanımlı değil.")

    app = Application.builder().token(settings.office_bot_token).build()

    add_prop_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(add_prop_start, pattern="^menu:add_prop$"),
            CallbackQueryHandler(convert_lead_to_prop_start, pattern="^convert:(slead|fsbo|rev):"),
            MessageHandler(filters.Regex(reply_btn_regex("➕ Portföy Ekle")), add_prop_start),
            CommandHandler("ekle", add_prop_start),
        ],
        states={
            P_LISTING_TYPE: [CallbackQueryHandler(add_prop_listing_type, pattern="^lt:")],
            P_PROP_TYPE: [CallbackQueryHandler(add_prop_type, pattern="^pt:")],
            P_CITY: [
                CallbackQueryHandler(add_prop_city_cb, pattern="^city:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_prop_city_text),
            ],
            P_DISTRICT: [
                CallbackQueryHandler(add_prop_district_cb, pattern="^dist:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_prop_district_text),
            ],
            P_NEIGHBORHOOD: [
                CallbackQueryHandler(add_prop_neighborhood_cb, pattern="^nb:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_prop_neighborhood_text),
            ],
            P_ROOMS: [
                CallbackQueryHandler(add_prop_rooms_cb, pattern="^rm:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_prop_rooms_text),
            ],
            P_AREA: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_prop_area)],
            P_FLOOR: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_prop_floor)],
            P_PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_prop_price)],
            P_SURVEY: [
                CallbackQueryHandler(add_prop_survey_toggle, pattern="^srv:toggle:"),
                CallbackQueryHandler(add_prop_survey_done, pattern="^srv:done$"),
            ],
            P_TITLE: [
                CallbackQueryHandler(add_prop_title_auto, pattern="^title:auto$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_prop_title_text),
            ],
            P_OWNER: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_prop_owner)],
            P_MEDIA: [
                CallbackQueryHandler(add_prop_choose_mode, pattern="^mode:(room|batch)$"),
                MessageHandler(filters.PHOTO | filters.VIDEO | filters.Document.ALL, add_prop_receive_media),
                CallbackQueryHandler(add_prop_shot_action, pattern="^shot:"),
                CallbackQueryHandler(add_prop_room_nav, pattern="^room:(next|skip)$"),
                CallbackQueryHandler(add_prop_finish, pattern="^media:done$"),
            ],
        },
        fallbacks=[
            CallbackQueryHandler(wiz_back, pattern="^wiz:back$"),
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    custom_reels_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(custom_reels_start, pattern="^creels:start:")],
        states={
            CUSTOM_REELS_MEDIA: [
                MessageHandler(filters.PHOTO | filters.VIDEO | filters.Document.ALL, custom_reels_receive),
                CallbackQueryHandler(custom_reels_go, pattern="^creels:go$"),
            ],
        },
        fallbacks=[
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    add_req_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(add_req_start, pattern="^menu:add_req$")],
        states={
            R_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_req_name)],
            R_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_req_phone)],
            R_LISTING_TYPE: [CallbackQueryHandler(add_req_listing_type, pattern="^rlt:")],
            R_PROP_TYPE: [CallbackQueryHandler(add_req_prop_type, pattern="^rpt:")],
            R_LOCATION: [
                CallbackQueryHandler(add_req_location_cb, pattern="^rloc:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_req_location_text),
            ],
            R_ROOMS: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_req_rooms)],
            R_SQM: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_req_sqm)],
            R_MAX_PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_req_price)],
        },
        fallbacks=[
            CallbackQueryHandler(wiz_back, pattern="^wiz:back$"),
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    reg_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(reg_start, pattern="^reg:start$")],
        states={
            REG_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, reg_name)],
            REG_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, reg_phone)],
        },
        fallbacks=[
            CallbackQueryHandler(wiz_back, pattern="^wiz:back$"),
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    fsbo_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(fsbo_add_start, pattern="^fsbo:add$")],
        states={
            F_URL_OR_DIST: [MessageHandler(filters.TEXT & ~filters.COMMAND, fsbo_url_or_dist)],
            F_OWNER: [MessageHandler(filters.TEXT & ~filters.COMMAND, fsbo_owner)],
            F_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, fsbo_phone)],
            F_PTYPE: [CallbackQueryHandler(fsbo_ptype, pattern="^fpt:")],
            F_PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, fsbo_price)],
            F_STATUS: [CallbackQueryHandler(fsbo_status, pattern="^fst:")],
            F_REMINDER: [CallbackQueryHandler(fsbo_finish, pattern="^frem:")],
        },
        fallbacks=[
            CallbackQueryHandler(wiz_back, pattern="^wiz:back$"),
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    search_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(search_start, pattern="^menu:search$")],
        states={
            SEARCH_QUERY: [MessageHandler(filters.TEXT & ~filters.COMMAND, search_execute)],
        },
        fallbacks=[
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    add_more_media_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(add_more_media_start, pattern="^mm:add:")],
        states={
            ADD_MORE_MEDIA: [
                MessageHandler(filters.PHOTO | filters.VIDEO | filters.Document.ALL, add_more_media_receive),
                CallbackQueryHandler(add_more_media_done, pattern="^mm:add_done:"),
            ],
        },
        fallbacks=[
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    edit_prop_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(
                edit_prop_start,
                pattern="^pedit:(price|title|features|description|owner_notes|eids_code|portal_url|location):",
            )
        ],
        states={
            EDIT_PROP_VALUE: [
                MessageHandler(filters.LOCATION, edit_prop_location),
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_prop_save),
            ],
        },
        fallbacks=[
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    app.add_handler(MessageHandler(filters.ChatType.PRIVATE, _track_incoming_middleware), group=-1)
    app.add_handler(
        MessageHandler(
            filters.UpdateType.CHANNEL_POST & (filters.TEXT | filters.AUDIO | filters.Document.ALL),
            handle_channel_bind,
        )
    )
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(CommandHandler("publish_stats", cmd_publish_stats))
    app.add_handler(CommandHandler("rapor", cmd_weekly_report))
    app.add_handler(CommandHandler("yetki_belgesi", cmd_set_auth_no))
    load_runtime_settings()
    app.add_handler(reg_conv)
    app.add_handler(fsbo_conv)
    app.add_handler(add_prop_conv)
    app.add_handler(custom_reels_conv)
    app.add_handler(add_more_media_conv)
    app.add_handler(edit_prop_conv)
    app.add_handler(add_req_conv)
    app.add_handler(search_conv)
    auth_no_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(adm_auth_no_start, pattern="^adm:auth_no$")],
        states={
            AUTH_NO_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, adm_auth_no_save)],
        },
        fallbacks=[
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )
    music_upload_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(adm_music_up_start, pattern="^adm:music_up$")],
        states={
            MUSIC_UPLOAD: [MessageHandler(filters.AUDIO | filters.Document.ALL, adm_music_up_save)],
        },
        fallbacks=[
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )
    assign_regions_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(adm_regions_txt_start, pattern="^adm:regions_txt:")],
        states={
            ASSIGN_REGIONS_TEXT: [MessageHandler(filters.TEXT & ~filters.COMMAND, adm_regions_txt_save)],
        },
        fallbacks=[
            CallbackQueryHandler(cancel_conv, pattern="^cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    app.add_handler(auth_no_conv)
    app.add_handler(music_upload_conv)
    app.add_handler(assign_regions_conv)
    app.add_handler(CallbackQueryHandler(handle_callbacks))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, handle_quick_url))
    return app


if __name__ == "__main__":
    logger.info("Ofis Botu başlatılıyor...")
    build_office_app().run_polling()
