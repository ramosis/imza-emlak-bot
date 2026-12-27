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
from services.i18n import ui_t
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
from services.telegram_media import (
    archive_and_cleanup_staged_media,
    classify_message_media,
    cleanup_paths,
    download_media_to_temp,
    extract_message_media_entry,
    has_media_source,
    normalize_image_bytes,
    resolve_reels_music_to_temp,
)

logger = logging.getLogger(__name__)
from office.ui import (
    ADD_MORE_MEDIA,
    CUSTOM_REELS_MEDIA,
    EDIT_PROP_VALUE,
    P_LISTING_TYPE,
    _cancel_kb,
    _is_authorized,
    _kb_for,
    _lang_for,
    _main_menu_keyboard,
    _property_actions_keyboard,
    _track_msg,
)

# -------------------- ÖZEL REELS MEDYA YÜKLEME --------------------

async def custom_reels_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    prop_id = int(query.data.split(":")[2])
    context.user_data["custom_reels_prop_id"] = prop_id
    context.user_data["custom_reels_items"] = []

    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🎬 Gönderdiklerimle Reels Üret", callback_data="creels:go")],
                [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
            ]
        ),
    )
    await query.edit_message_text(
        ui_t(
            lang,
            "📹 <b>Özel Reels Üretimi</b>\n\n"
            "Portföy fotoğraflarından bağımsız olarak, sadece bu Reels videosunda kullanmak istediğiniz "
            "<b>fotoğrafları (istediğiniz sırayla)</b> veya <b>1 adet ham videoyu</b> şimdi gönderin.\n\n"
            "Bitince aşağıdaki butona basın:",
            "📹 <b>Benutzerdefinierte Reels-Erstellung</b>\n\n"
            "Senden Sie jetzt unabhängig von den Objektfotos die gewünschten <b>Fotos (in Wunschreihenfolge)</b> "
            "oder <b>1 Rohvideo</b> für dieses Reel.\n\n"
            "Danach unten tippen:",
        ),
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return CUSTOM_REELS_MEDIA


async def custom_reels_receive(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    items: List[Dict[str, Any]] = context.user_data.setdefault("custom_reels_items", [])
    mtype, file_id, is_doc, ext = classify_message_media(update.message)
    if is_doc and mtype is None:
        await update.message.reply_text(
            ui_t(
                lang,
                "⚠️ Bu dosya geçerli bir fotoğraf veya video değil. Lütfen fotoğraf/video gönderin.",
                "⚠️ Keine gültige Bild-/Videodatei. Bitte Foto oder Video senden.",
            )
        )
        return CUSTOM_REELS_MEDIA
    if not mtype or not file_id:
        return CUSTOM_REELS_MEDIA
    items.append({"type": mtype, "file_id": file_id, "is_doc": is_doc, "ext": ext})

    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(f"🎬 Reels Üret ({len(items)} medya)", callback_data="creels:go")],
                [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
            ]
        ),
    )
    await update.message.reply_text(
        ui_t(
            lang,
            f"📥 Reels medyası alındı ({len(items)}). Sırayla eklemeye devam edebilir veya üretebilirsiniz:",
            f"📥 Medium erhalten ({len(items)}). Weitere hinzufügen oder jetzt erstellen:",
        ),
        reply_markup=kb,
    )
    return CUSTOM_REELS_MEDIA


async def custom_reels_go(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    prop_id = context.user_data.pop("custom_reels_prop_id", 0)
    items: List[Dict[str, str]] = context.user_data.pop("custom_reels_items", [])
    prop = db.get_property(prop_id)

    if not prop or not items:
        await query.edit_message_text(
            ui_t(lang, "⚠️ En az 1 fotoğraf veya video göndermelisiniz.", "⚠️ Mindestens 1 Foto oder Video senden."),
            reply_markup=_main_menu_keyboard(uid),
        )
        return ConversationHandler.END

    status_msg = await query.edit_message_text(
        ui_t(lang, "🎬 Özel Reels videosu hazırlanıyor... (10-25 saniye sürebilir)", "🎬 Reels-Video wird erstellt... (10–25 Sek.)")
    )
    tmp_dir = Path(tempfile.mkdtemp(prefix="creels_in_"))
    out_video = None
    try:
        photos: List[Path] = []
        video_path = None
        for idx, it in enumerate(items):
            tg_file = await context.bot.get_file(it["file_id"])
            ext = ".mp4" if it["type"] == "video" else ".jpg"
            dest = tmp_dir / f"in_{idx:02d}{ext}"
            if it["type"] == "photo" and it.get("is_doc"):
                raw = bytes(await tg_file.download_as_bytearray())
                dest.write_bytes(normalize_image_bytes(raw))
            else:
                await tg_file.download_to_drive(custom_path=str(dest))
            if it["type"] == "video" and video_path is None:
                video_path = dest
            elif it["type"] == "photo":
                photos.append(dest)

        reels_theme = context.user_data.get("reels_theme", DEFAULT_THEME)
        music_choice = context.user_data.get("reels_music", "default")
        music_path, mute_music = await resolve_reels_music_to_temp(context.bot, music_choice, db, tmp_dir)
        if video_path:
            out_video = await asyncio.to_thread(
                generate_reels_from_video, prop, video_path, theme=reels_theme, music_path=music_path, mute=mute_music
            )
        else:
            out_video = await asyncio.to_thread(
                generate_reels_from_photos, prop, photos, theme=reels_theme, music_path=music_path, mute=mute_music
            )

        sent_v = await context.bot.send_video(
            chat_id=query.message.chat_id,
            video=out_video.read_bytes(),
            caption=f"🎬 {prop['code']} — Özel Seçiminizle Hazırlanan Reels!",
            supports_streaming=True,
        )
        _track_msg(context, sent_v.message_id)
        vid_fid = sent_v.video.file_id if sent_v.video else ""
        await archive_processed_media(context.bot, prop, "reels", sent_file_id=vid_fid)
        await status_msg.delete()
    except Exception as exc:
        logger.exception("Özel Reels hatası")
        await status_msg.edit_text(f"❌ Reels üretilirken hata oluştu: {exc}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        if out_video:
            cleanup_paths(out_video)
    return ConversationHandler.END


# -------------------- SONRADAN MEDYA EKLEME & HIZLI DÜZENLEME --------------------

async def add_more_media_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    prop_id = int(query.data.split(":")[2])
    context.user_data["add_more_prop_id"] = prop_id
    context.user_data["add_more_count"] = 0
    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("✅ Yüklemeyi Bitir", callback_data=f"mm:add_done:{prop_id}")]]
        ),
    )
    await query.edit_message_text(
        ui_t(
            lang,
            "➕ <b>Portföye Yeni Medya Ekle</b>\n\n"
            "Eklemek istediğiniz fotoğraf veya videoları şimdi peş peşe gönderin.\n"
            "Bitince aşağıdaki butona basın:",
            "➕ <b>Medien zum Objekt hinzufügen</b>\n\n"
            "Senden Sie jetzt nacheinander Fotos oder Videos.\n"
            "Klicken Sie anschließend unten auf Abschließen:",
        ),
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return ADD_MORE_MEDIA


async def add_more_media_receive(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    prop_id = context.user_data.get("add_more_prop_id", 0)
    prop = db.get_property(prop_id)
    if not prop:
        return ConversationHandler.END

    try:
        entry = await extract_message_media_entry(context.bot, update.message, MEDIA_DIR / prop["code"])
    except ValueError:
        await update.message.reply_text(
            ui_t(
                lang,
                "⚠️ Bu dosya geçerli bir fotoğraf veya video değil. Lütfen fotoğraf/video gönderin.",
                "⚠️ Keine gültige Bild-/Videodatei. Bitte Foto oder Video senden.",
            )
        )
        return ADD_MORE_MEDIA
    if not entry:
        return ADD_MORE_MEDIA

    existing_photos = [m for m in db.get_property_media(prop_id) if m.get("media_type") == "photo"]
    is_cover_flag = 1 if (entry["type"] == "photo" and len(existing_photos) == 0) else 0
    mid = db.add_media(
        prop_id,
        entry["type"],
        file_path=entry.get("file_path", ""),
        telegram_file_id=entry.get("file_id", ""),
        room_label="Genel",
        is_cover=is_cover_flag,
    )
    await archive_and_cleanup_staged_media(
        context.bot,
        db,
        prop,
        mid,
        entry["type"],
        file_path_str=entry.get("file_path", ""),
        telegram_file_id=entry.get("file_id", ""),
        room_label="Genel",
    )

    cnt = context.user_data.get("add_more_count", 0) + 1
    context.user_data["add_more_count"] = cnt
    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
            [[InlineKeyboardButton(f"✅ Yüklemeyi Bitir ({cnt} yeni eklendi)", callback_data=f"mm:add_done:{prop_id}")]]
        ),
    )
    await update.message.reply_text(
        ui_t(
            lang,
            f"📥 Kaydedildi ({cnt} yeni medya). Devam edebilir veya bitirebilirsiniz:",
            f"📥 Gespeichert ({cnt} neu). Weiter senden oder beenden:",
        ),
        reply_markup=kb,
    )
    return ADD_MORE_MEDIA


async def add_more_media_done(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    prop_id = int(query.data.split(":")[2])
    context.user_data.pop("add_more_prop_id", None)
    cnt = context.user_data.pop("add_more_count", 0)
    prop = db.get_property(prop_id)
    if prop:
        await query.edit_message_text(
            ui_t(lang, f"✅ <b>{cnt} yeni medya</b> portföye eklendi!", f"✅ <b>{cnt} neue Medien</b> hinzugefügt!")
            + f"\n\n{format_property_card(prop, include_owner=True, lang=lang)}",
            reply_markup=_property_actions_keyboard(prop_id, uid),
            parse_mode=ParseMode.HTML,
        )
    return ConversationHandler.END


async def convert_lead_to_prop_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    if not _is_authorized(user_id):
        return ConversationHandler.END

    _, lead_kind, lead_id_s = query.data.split(":")
    lead_id = int(lead_id_s)
    new_prop: Dict[str, Any] = {"city": settings.office_city, "created_by": user_id}
    summary_lines: List[str] = []

    if lead_kind == "slead":
        lead = db.get_seller_lead(lead_id)
        if not lead:
            await query.edit_message_text("Başvuru bulunamadı.", reply_markup=_main_menu_keyboard(user_id))
            return ConversationHandler.END
        new_prop["owner_name"] = lead.get("name", "")
        new_prop["owner_phone"] = lead.get("phone", "")
        if lead.get("details"):
            new_prop["owner_notes"] = f"Satıcı başvurusu #{lead_id}: {lead['details']}"
        if lead.get("district"):
            summary_lines.append(f"📍 Bölge notu: {lead['district']}")
        summary_lines.append(f"👤 {lead.get('name', '-')} ({lead.get('phone') or '-'})")
        if lead.get("details"):
            summary_lines.append(f"📝 {lead['details']}")
        src_title = f"Satıcı Başvurusu #{lead_id}"
    else:
        lead = db.get_fsbo_lead(lead_id)
        if not lead:
            await query.edit_message_text("FSBO kaydı bulunamadı.", reply_markup=_main_menu_keyboard(user_id))
            return ConversationHandler.END
        new_prop["owner_name"] = lead.get("advertiser_name") or lead.get("owner_name", "")
        new_prop["owner_phone"] = lead.get("phone", "")
        if lead.get("title"):
            new_prop["title"] = lead["title"]
        if lead.get("gross_sqm"):
            new_prop["gross_sqm"] = int(lead["gross_sqm"])
            new_prop["area_sqm"] = int(lead.get("net_sqm") or lead["gross_sqm"])
        if lead.get("net_sqm"):
            new_prop["net_sqm"] = int(lead["net_sqm"])
        notes_parts = [f"FSBO #{lead_id}"]
        if lead.get("title"):
            notes_parts.append(lead["title"])
        if lead.get("notes"):
            notes_parts.append(lead["notes"])
        if lead.get("specs_text"):
            notes_parts.append(lead["specs_text"])
        if lead.get("price"):
            notes_parts.append(f"İlk ilan fiyatı: {format_price(lead['price'])}")
        new_prop["owner_notes"] = " | ".join(notes_parts)
        if lead.get("listing_url"):
            new_prop["portal_url"] = lead["listing_url"]
        if lead.get("lat") and lead.get("lng"):
            new_prop["lat"] = float(lead["lat"])
            new_prop["lng"] = float(lead["lng"])
            summary_lines.append(
                f"🗺 <a href=\"https://maps.google.com/?q={lead['lat']},{lead['lng']}\">Konum Pini Aktarıldı</a>"
            )
        summary_lines.append(f"👤 {new_prop['owner_name'] or '-'} ({lead.get('phone') or '-'})")
        if lead.get("property_type"):
            summary_lines.append(f"🏠 {lead['property_type']}")
        if lead.get("price"):
            summary_lines.append(f"💰 {format_price(lead['price'])}")
        if lead.get("district"):
            summary_lines.append(f"📍 {lead['district']}")
        src_title = f"FSBO Kaydı #{lead_id}"

    context.user_data["new_prop"] = new_prop
    context.user_data["survey_keys"] = []
    context.user_data["new_prop_media"] = []
    context.user_data["room_queue"] = []
    context.user_data["room_idx"] = 0

    kb = _kb_for(
        user_id,
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🏷 Satılık", callback_data="lt:satilik"),
                    InlineKeyboardButton("🔑 Kiralık", callback_data="lt:kiralik"),
                ],
                [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
            ]
        ),
    )
    lang = _lang_for(user_id)
    msg = (
        ui_t(
            lang,
            f"➕ <b>{src_title} → Portföye Çevir</b>\n\n<i>Ön doldurulan bilgiler:</i>\n",
            f"➕ <b>{src_title} → In Objekt umwandeln</b>\n\n<i>Übernommene Daten:</i>\n",
        )
        + "\n".join(summary_lines)
        + ui_t(lang, "\n\n1/11 — İlan türünü seçin:", "\n\n1/11 — Inseratsart wählen:")
    )
    await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return P_LISTING_TYPE


async def edit_prop_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    _, field, prop_id_s = query.data.split(":")
    context.user_data["edit_prop_id"] = int(prop_id_s)
    context.user_data["edit_prop_field"] = field
    prompts = {
        "price": ui_t(lang, "💰 Yeni <b>fiyatı (TL)</b> yazın (örn: 9250000 veya 9.25m):", "💰 Neuen <b>Preis (TL)</b> eingeben (z.B. 9250000 oder 9.25m):"),
        "title": ui_t(lang, "📌 Yeni <b>ilan başlığını</b> yazın:", "📌 Neuen <b>Inseratstitel</b> eingeben:"),
        "features": ui_t(lang, "✨ Yeni <b>özellikleri</b> yazın (örn: Asansörlü, Kapalı Otopark, Balkonlu; temizlemek için <code>-</code>):", "✨ Neue <b>Ausstattung</b> eingeben (<code>-</code> zum Leeren):"),
        "description": ui_t(lang, "📝 Yeni <b>ilan açıklamasını</b> yazın (temizlemek için <code>-</code>):", "📝 Neue <b>Beschreibung</b> eingeben (<code>-</code> zum Leeren):"),
        "owner_notes": ui_t(lang, "🔒 Yeni <b>mal sahibi / gizli ofis notunu</b> yazın (müşterilere gizlidir; temizlemek için <code>-</code>):", "🔒 Neue <b>Eigentümer- / Büronotiz</b> eingeben (<code>-</code> zum Leeren):"),
        "eids_code": ui_t(lang, "🛡 <b>EİDS / Doğrulanmış İlan Numarasını</b> yazın (temizlemek için <code>-</code>):", "🛡 <b>EİDS-Code / Inserat-Nr.</b> eingeben (<code>-</code> zum Leeren):"),
        "portal_url": ui_t(lang, "🔗 <b>Doğrulanmış İlan Linkini</b> yapıştırın (Sahibinden / Hepsiemlak vb., temizlemek için <code>-</code>):", "🔗 <b>Verifizierten Inseratslink</b> einfügen (<code>-</code> zum Leeren):"),
        "location": ui_t(
            lang,
            "📍 Telegram'daki <b>📎 (Ataş) → Konum</b> menüsünden portföyün konumunu paylaşın.\n"
            "<i>(Müşterilere gizlidir, sadece ofis panelinde Google Haritalar linki olarak görünür. Temizlemek için <code>-</code> yazın.)</i>",
            "📍 Teilen Sie den Standort über <b>📎 → Standort</b> in Telegram.\n"
            "<i>(Für Kunden verborgen. <code>-</code> zum Entfernen senden.)</i>",
        ),
    }
    await query.edit_message_text(
        prompts.get(field, ui_t(lang, "Yeni değeri yazın:", "Neuen Wert eingeben:")),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return EDIT_PROP_VALUE


async def edit_prop_location(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if context.user_data.get("edit_prop_field") != "location" or not update.message or not update.message.location:
        return EDIT_PROP_VALUE
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    prop_id = context.user_data.pop("edit_prop_id", 0)
    context.user_data.pop("edit_prop_field", None)
    loc = update.message.location
    db.update_property_location(prop_id, loc.latitude, loc.longitude)
    prop = db.get_property(prop_id)
    if prop:
        await update.message.reply_text(
            f"{ui_t(lang, '✅ Konum kaydedildi!', '✅ Standort gespeichert!')}\n\n{format_property_card(prop, include_owner=True, lang=lang)}",
            reply_markup=_property_actions_keyboard(prop_id, uid),
            parse_mode=ParseMode.HTML,
        )
    return ConversationHandler.END


async def edit_prop_save(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    prop_id = context.user_data.pop("edit_prop_id", 0)
    field = context.user_data.pop("edit_prop_field", "")
    raw = update.message.text.strip()

    if field == "location":
        if raw == "-":
            db.update_property_location(prop_id, 0.0, 0.0)
            prop = db.get_property(prop_id)
            if prop:
                await update.message.reply_text(
                    f"{ui_t(lang, '✅ Konum temizlendi!', '✅ Standort entfernt!')}\n\n{format_property_card(prop, include_owner=True, lang=lang)}",
                    reply_markup=_property_actions_keyboard(prop_id, uid),
                    parse_mode=ParseMode.HTML,
                )
            return ConversationHandler.END
        context.user_data["edit_prop_id"] = prop_id
        context.user_data["edit_prop_field"] = field
        await update.message.reply_text(
            ui_t(
                lang,
                "⚠️ Lütfen Telegram'dan <b>Konum (📎 → Konum)</b> paylaşın veya temizlemek için <code>-</code> yazın:",
                "⚠️ Bitte teilen Sie einen <b>Standort (📎 → Standort)</b> oder senden Sie <code>-</code>:",
            ),
            reply_markup=_cancel_kb(uid),
            parse_mode=ParseMode.HTML,
        )
        return EDIT_PROP_VALUE

    old_price = 0
    if field == "price":
        val: Any = parse_price(raw)
        if val <= 0:
            context.user_data["edit_prop_id"] = prop_id
            context.user_data["edit_prop_field"] = field
            await update.message.reply_text(
                ui_t(lang, "⚠️ Geçerli bir fiyat yazın (örn: 9250000 veya 9.25m):", "⚠️ Bitte einen gültigen Preis eingeben (z.B. 9250000 oder 9.25m):"),
                reply_markup=_cancel_kb(uid),
            )
            return EDIT_PROP_VALUE
        old_prop = db.get_property(prop_id)
        old_price = int(old_prop["price"]) if old_prop and old_prop.get("price") else 0
    elif field in ("features", "description", "owner_notes", "eids_code", "portal_url") and raw == "-":
        val = ""
    else:
        val = raw

    db.update_property_field(prop_id, field, val)
    prop = db.get_property(prop_id)
    if prop:
        prefix = ui_t(lang, "✅ Güncellendi!", "✅ Aktualisiert!")
        if field == "price" and old_price > 0 and val < old_price:
            matches = db.find_matching_requests(prop)
            sent_cust = await notify_price_drop_customers(prop, old_price, matches)
            prefix = ui_t(
                lang,
                f"📉 <b>Fiyat düştü!</b> (<s>{format_price(old_price)}</s> → <b>{format_price(val)}</b>)\n"
                f"🎯 Eşleşen talep: <b>{len(matches)}</b> | 📣 Müşteri botundan <b>{sent_cust}</b> aboneye fırsat bildirimi gönderildi!",
                f"📉 <b>Preis reduziert!</b> (<s>{format_price(old_price)}</s> → <b>{format_price(val)}</b>)\n"
                f"🎯 Passende Gesuche: <b>{len(matches)}</b> | 📣 <b>{sent_cust}</b> Suchkunden benachrichtigt!",
            )
        await update.message.reply_text(
            f"{prefix}\n\n{format_property_card(prop, include_owner=True, lang=lang)}",
            reply_markup=_property_actions_keyboard(prop_id, uid),
            parse_mode=ParseMode.HTML,
        )
    return ConversationHandler.END


