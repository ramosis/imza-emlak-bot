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
    cleanup_paths,
    download_media_to_temp,
    has_media_source,
    resolve_reels_music_to_temp,
)

logger = logging.getLogger(__name__)
from office.ui import (
    EXCLUDED_QUICK_REELS_ROOMS,
    QUICK_ROOM_TAGS,
    _kb_for,
    _lang_for,
    _reels_picker_keyboard,
    _safe_edit_or_send,
    _track_msg,
)

async def handle_studio_callbacks(query, data: str, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    uid = query.from_user.id
    lang = _lang_for(uid)
    if data.startswith("prop:images:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return True
        media = db.get_property_media(prop_id)
        photos = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        if not photos:
            if prop.get("status") not in ("pasif", "satildi"):
                db.ensure_photo_task(
                    prop["id"],
                    prop["code"],
                    prop["title"],
                    int(prop.get("created_by") or query.from_user.id),
                )
            kb = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("📸 Şimdi Fotoğraf Ekle", callback_data=f"mm:add:{prop_id}")],
                    [InlineKeyboardButton("⬅️ Portföye Dön", callback_data=f"prop:view:{prop_id}")],
                ]
            )
            await _safe_edit_or_send(
                query,
                f"⚠️ <b>{prop['code']}</b> portföyünde fotoğraf yok!\n\n"
                "Tasarım Stüdyosu için önce en az 1 fotoğraf eklemelisiniz. "
                "Portföy sahibine <b>\"Fotoğraf Eklenecek\"</b> görevi kaydedildi.",
                context=context,
                reply_markup=kb,
                parse_mode=ParseMode.HTML,
            )
            return True
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🏛 Editoryal Lüks (Story + Post)", callback_data=f"img:gen:{prop_id}:editorial_dark")],
                [InlineKeyboardButton("🤍 Minimalist Mimari (Story + Post)", callback_data=f"img:gen:{prop_id}:minimal_cream")],
                [InlineKeyboardButton("🎯 Kurumsal Yatırım (Story + Post)", callback_data=f"img:gen:{prop_id}:investment_navy")],
                [
                    InlineKeyboardButton("🎠 Karusel (Lüks)", callback_data=f"img:carousel:{prop_id}:editorial_dark"),
                    InlineKeyboardButton("🎠 Karusel (Mimari)", callback_data=f"img:carousel:{prop_id}:minimal_cream"),
                ],
                [InlineKeyboardButton("🏆 SATILDI / KİRALANDI Kartı", callback_data=f"img:sold:{prop_id}:editorial_dark")],
                [InlineKeyboardButton("⬅️ Portföye Dön", callback_data=f"prop:view:{prop_id}")],
            ]
        )
        await _safe_edit_or_send(
            query,
            f"🎨 <b>{prop['code']} — Tasarım Stüdyosu</b>\n\n"
            "• <b>Editoryal Lüks:</b> Koyu antrasit, şampanya altın ve buzlu cam kart.\n"
            "• <b>Minimalist Mimari:</b> Sıcak krem dergi kapağı (Architectural Digest stili).\n"
            "• <b>Kurumsal Yatırım:</b> Derin lacivert & bakır vurgu (Arsa/Tarla/Fırsat).\n"
            "• <b>Karusel:</b> Kapak + temiz oda slaytları + marka kapanış kartı.\n"
            "• <b>SATILDI / KİRALANDI Kartı:</b> Sosyal kanıt paylaşım görseli.",
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("img:gen:"):
        _, _, prop_id_s, theme = data.split(":")
        prop_id = int(prop_id_s)
        prop = db.get_property(prop_id)
        media = db.get_property_media(prop_id)
        photo_rows = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        if not prop or not photo_rows:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="⚠️ Görsel üretmek için bu portföyde en az 1 fotoğraf olmalı.",
            )
            return True

        theme_label = THEMES.get(theme, THEMES[DEFAULT_THEME])["name"]
        status_msg = await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=f"🎨 <b>{theme_label}</b> temasıyla Story (9:16) ve Post (4:5) hazırlanıyor...",
            parse_mode=ParseMode.HTML,
        )
        tmp_dir = None
        story_path = post_path = None
        try:
            tmp_dir, dl_items = await download_media_to_temp(context.bot, [photo_rows[0]])
            if not dl_items:
                raise RuntimeError("Fotoğraf Telegram'dan indirilemedi.")
            chosen_photo = dl_items[0][1]
            story_path = await asyncio.to_thread(generate_branded_image, prop, chosen_photo, "story", theme)
            post_path = await asyncio.to_thread(generate_branded_image, prop, chosen_photo, "post", theme)
            m_st = await context.bot.send_photo(
                chat_id=query.message.chat_id,
                photo=story_path.read_bytes(),
                caption=f"📱 {prop['code']} — {theme_label} Story (9:16)",
            )
            _track_msg(context, m_st.message_id)
            m_po = await context.bot.send_photo(
                chat_id=query.message.chat_id,
                photo=post_path.read_bytes(),
                caption=f"🖼 {prop['code']} — {theme_label} Post (4:5)",
            )
            _track_msg(context, m_po.message_id)
            pack = generate_social_pack(prop)
            await archive_processed_media(
                context.bot, prop, "story", sent_file_id=m_st.photo[-1].file_id if m_st.photo else ""
            )
            await archive_processed_media(
                context.bot,
                prop,
                "post",
                extra_caption=pack["instagram"],
                sent_file_id=m_po.photo[-1].file_id if m_po.photo else "",
            )
            await status_msg.delete()
        except Exception as exc:
            logger.exception("Görsel üretme hatası")
            await status_msg.edit_text(f"❌ Görsel üretilirken hata oluştu: {exc}")
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            cleanup_paths(*(p for p in (story_path, post_path) if p))
        return True

    if data.startswith("img:carousel:"):
        _, _, prop_id_s, theme = data.split(":")
        prop_id = int(prop_id_s)
        prop = db.get_property(prop_id)
        media = db.get_property_media(prop_id)
        photo_rows = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        if not prop or not photo_rows:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="⚠️ Karusel üretmek için bu portföyde en az 1 fotoğraf olmalı.",
            )
            return True

        theme_label = THEMES.get(theme, THEMES[DEFAULT_THEME])["name"]
        status_msg = await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=f"🎠 <b>{theme_label}</b> Kaydırmalı Karusel seti hazırlanıyor...",
            parse_mode=ParseMode.HTML,
        )
        tmp_dir = None
        slide_paths: List[Path] = []
        try:
            tmp_dir, dl_items = await download_media_to_temp(context.bot, photo_rows[:7])
            if not dl_items:
                raise RuntimeError("Fotoğraflar Telegram'dan indirilemedi.")
            items = [(p, m.get("room_label", "")) for m, p in dl_items]
            slide_paths = await asyncio.to_thread(generate_carousel, prop, items, theme)
            group = []
            for idx, sp in enumerate(slide_paths):
                cap = f"🎠 {prop['code']} — {theme_label} Karusel ({len(slide_paths)} slayt)" if idx == 0 else None
                group.append(InputMediaPhoto(media=sp.read_bytes(), caption=cap))
            msgs = await context.bot.send_media_group(chat_id=query.message.chat_id, media=group)
            for msg_i in msgs:
                _track_msg(context, msg_i.message_id)
            pack = generate_social_pack(prop)
            cover_fid = msgs[0].photo[-1].file_id if (msgs and msgs[0].photo) else ""
            await archive_processed_media(context.bot, prop, "post", extra_caption=pack["instagram"], sent_file_id=cover_fid)
            await status_msg.delete()
        except Exception as exc:
            logger.exception("Karusel üretme hatası")
            await status_msg.edit_text(f"❌ Karusel üretilirken hata oluştu: {exc}")
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            cleanup_paths(*slide_paths)
        return True

    if data.startswith("img:sold:"):
        _, _, prop_id_s, theme = data.split(":")
        prop_id = int(prop_id_s)
        prop = db.get_property(prop_id)
        media = db.get_property_media(prop_id)
        photo_rows = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        if not prop or not photo_rows:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="⚠️ Kart üretmek için bu portföyde en az 1 fotoğraf olmalı.",
            )
            return True

        label = "SATILDI" if prop.get("listing_type") == "satilik" else "KİRALANDI"
        status_msg = await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=f"🏆 {label} kartı hazırlanıyor...",
        )
        tmp_dir = None
        post_sold = None
        try:
            tmp_dir, dl_items = await download_media_to_temp(context.bot, [photo_rows[0]])
            if not dl_items:
                raise RuntimeError("Fotoğraf Telegram'dan indirilemedi.")
            chosen_photo = dl_items[0][1]
            post_sold = await asyncio.to_thread(generate_sold_card, prop, chosen_photo, "post", theme)
            m_s = await context.bot.send_photo(
                chat_id=query.message.chat_id,
                photo=post_sold.read_bytes(),
                caption=f"🏆 {prop['code']} — Hazır {label} Sosyal Kanıt Kartı (4:5)",
            )
            _track_msg(context, m_s.message_id)
            await archive_processed_media(
                context.bot, prop, "post", sent_file_id=m_s.photo[-1].file_id if m_s.photo else ""
            )
            await status_msg.delete()
        except Exception as exc:
            logger.exception("Satıldı kartı hatası")
            await status_msg.edit_text(f"❌ Kart üretilirken hata oluştu: {exc}")
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            if post_sold:
                cleanup_paths(post_sold)
        return True

    if data.startswith("prop:get_raw:"):
        prop_id = int(data.split(":")[2])
        sent = await send_raw_from_archive(context.bot, query.message.chat_id, prop_id)
        for mid in sent:
            _track_msg(context, mid)
        if not sent:
            m_empty = await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="📥 Bu portföye ait ham medya bulunamadı.",
            )
            _track_msg(context, m_empty.message_id)
        return True

    if data.startswith("prop:get_proc:"):
        prop_id = int(data.split(":")[2])
        sent = await send_processed_from_archive(context.bot, query.message.chat_id, prop_id)
        for mid in sent:
            _track_msg(context, mid)
        if not sent:
            m_empty = await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="✨ Bu portföy için henüz üretilmiş Story/Post/Reels yok. Önce üstteki butonlardan üretebilirsiniz.",
            )
            _track_msg(context, m_empty.message_id)
        return True

    # -------------------- MEDYA YÖNETİCİSİ & DÜZENLEME MENÜSÜ --------------------
    if data.startswith("prop:media_mgr:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        media = db.get_property_media(prop_id)
        if not prop:
            return True
        rows: List[List[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton("➕ Fotoğraf / Video Ekle", callback_data=f"mm:add:{prop_id}"),
                InlineKeyboardButton("📸 Tümünü Albüm Gönder", callback_data=f"prop:get_raw:{prop_id}"),
            ]
        ]
        room_counts: Dict[str, int] = {}
        for m in media:
            rlabel = m.get("room_label") or "Genel"
            room_counts[rlabel] = room_counts.get(rlabel, 0) + 1
            icon = "🎬" if m["media_type"] == "video" else "🖼"
            star = " ⭐ (Kapak)" if m.get("is_cover") else ""
            rows.append(
                [
                    InlineKeyboardButton(
                        f"{icon} {rlabel} #{room_counts[rlabel]}{star}",
                        callback_data=f"mm:item:{prop_id}:{m['id']}",
                    )
                ]
            )
        rows.append([InlineKeyboardButton("⬅️ Portföye Dön", callback_data=f"prop:view:{prop_id}")])
        await _safe_edit_or_send(
            query,
            f"🖼 <b>{prop['code']} — Medya Yönetimi ({len(media)} kayıt)</b>\n\n"
            "Yeni fotoğraf/video ekleyebilir, tümünü albüm olarak alabilir veya kapak/etiket/silme için bir kare seçebilirsiniz:",
            context=context,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("mm:item:"):
        _, _, prop_id_s, mid_s = data.split(":")
        prop_id, mid = int(prop_id_s), int(mid_s)
        item = db.get_media_item(mid)
        if not item:
            await _safe_edit_or_send(query, "Medya bulunamadı.", context=context)
            return True
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("⭐ Kapak Yap", callback_data=f"mm:cover:{prop_id}:{mid}"),
                    InlineKeyboardButton("🏷 Oda Etiketi", callback_data=f"mm:tag_menu:{prop_id}:{mid}"),
                ],
                [
                    InlineKeyboardButton("🗑 Bu Medyayı Sil", callback_data=f"mm:del:{prop_id}:{mid}"),
                ],
                [InlineKeyboardButton("⬅️ Medya Listesi", callback_data=f"prop:media_mgr:{prop_id}")],
            ]
        )
        room_label = item.get("room_label") or "Genel"
        is_cover_lbl = "Evet ⭐" if item.get("is_cover") else "Hayır"
        caption = (
            f"🖼 <b>Medya #{mid}</b>\n"
            f"🏷 <b>Oda Etiketi:</b> {room_label}\n"
            f"⭐ <b>Kapak:</b> {is_cover_lbl}"
        )
        fid = (item.get("telegram_file_id") or "").strip()
        fp = (item.get("file_path") or "").strip()
        photo_src: Any = fid if fid else (Path(fp).read_bytes() if (fp and Path(fp).exists()) else None)
        if photo_src and item["media_type"] == "photo":
            sent_ph = await context.bot.send_photo(
                chat_id=query.message.chat_id,
                photo=photo_src,
                caption=caption,
                reply_markup=kb,
                parse_mode=ParseMode.HTML,
            )
            _track_msg(context, sent_ph.message_id)
        else:
            await _safe_edit_or_send(query, caption, context=context, reply_markup=kb, parse_mode=ParseMode.HTML)
        return True

    if data.startswith("mm:cover:"):
        _, _, prop_id_s, mid_s = data.split(":")
        prop_id, mid = int(prop_id_s), int(mid_s)
        db.set_cover_media(prop_id, mid)
        item = db.get_media_item(mid)
        room_label = (item.get("room_label") or "Genel") if item else "Genel"
        new_caption = (
            f"🏷 <b>Oda Etiketi:</b> {room_label}\n"
            f"⭐ <b>Kapak:</b> Evet ✅"
        )
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🏷 Oda Etiketi", callback_data=f"mm:tag_menu:{prop_id}:{mid}"),
                    InlineKeyboardButton("🗑 Bu Medyayı Sil", callback_data=f"mm:del:{prop_id}:{mid}"),
                ],
                [InlineKeyboardButton("⬅️ Medya Listesi", callback_data=f"prop:media_mgr:{prop_id}")],
            ]
        )
        msg = query.message
        if msg and (msg.photo or msg.video):
            try:
                await query.edit_message_caption(caption=new_caption, reply_markup=kb, parse_mode=ParseMode.HTML)
            except Exception:
                sent = await context.bot.send_message(
                    chat_id=msg.chat_id,
                    text="⭐ Kapak fotoğrafı güncellendi!",
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton("⬅️ Medya Yönetimine Dön", callback_data=f"prop:media_mgr:{prop_id}")]]
                    ),
                )
                _track_msg(context, sent.message_id)
        else:
            await _safe_edit_or_send(
                query,
                "⭐ Kapak fotoğrafı güncellendi!",
                context=context,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("⬅️ Medya Yönetimine Dön", callback_data=f"prop:media_mgr:{prop_id}")]]
                ),
            )
        return True

    if data.startswith("mm:del:"):
        _, _, prop_id_s, mid_s = data.split(":")
        prop_id, mid = int(prop_id_s), int(mid_s)
        db.delete_media(mid)
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=ui_t(
                lang,
                "🗑 Medya portföyden silindi.",
                "🗑 Medium aus dem Objekt gelöscht.",
            ),
            reply_markup=_kb_for(
                uid,
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton("⬅️ Medya Yönetimine Dön", callback_data=f"prop:media_mgr:{prop_id}")]]
                ),
            ),
        )
        return True

    if data.startswith("mm:tag_menu:"):
        _, _, prop_id_s, mid_s = data.split(":")
        prop_id, mid = int(prop_id_s), int(mid_s)
        rows: List[List[InlineKeyboardButton]] = []
        pair: List[InlineKeyboardButton] = []
        for idx_t, tag in enumerate(QUICK_ROOM_TAGS):
            pair.append(InlineKeyboardButton(tag, callback_data=f"mm:tag_set:{prop_id}:{mid}:{idx_t}"))
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        rows.append([InlineKeyboardButton("⬅️ Geri", callback_data=f"prop:media_mgr:{prop_id}")])
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=ui_t(lang, "🏷 Bu kare için yeni oda etiketini seçin:", "🏷 Neues Raum-Label für diese Aufnahme wählen:"),
            reply_markup=_kb_for(uid, InlineKeyboardMarkup(rows)),
        )
        return True

    if data.startswith("mm:tag_set:"):
        _, _, prop_id_s, mid_s, tag_idx_s = data.split(":")
        prop_id, mid, tag_idx = int(prop_id_s), int(mid_s), int(tag_idx_s)
        new_tag = QUICK_ROOM_TAGS[tag_idx] if 0 <= tag_idx < len(QUICK_ROOM_TAGS) else "Genel"
        db.update_media_room(mid, new_tag)
        await query.edit_message_text(
            ui_t(
                lang,
                f"✅ Oda etiketi <b>{new_tag}</b> olarak güncellendi!",
                f"✅ Raum-Label auf <b>{new_tag}</b> aktualisiert!",
            ),
            reply_markup=_kb_for(
                uid,
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton("⬅️ Medya Yönetimine Dön", callback_data=f"prop:media_mgr:{prop_id}")]]
                ),
            ),
            parse_mode=ParseMode.HTML,
        )
        return True


    if data.startswith("rtheme:"):
        _, prop_id_s, new_theme = data.split(":")
        prop_id = int(prop_id_s)
        context.user_data["reels_theme"] = new_theme
        data = f"prop:reels:{prop_id}"

    if data.startswith("prop:reels:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return True
        media = db.get_property_media(prop_id)
        has_any_media = any(has_media_source(m) for m in media)
        if not has_any_media:
            if prop.get("status") not in ("pasif", "satildi"):
                db.ensure_photo_task(
                    prop["id"],
                    prop["code"],
                    prop["title"],
                    int(prop.get("created_by") or query.from_user.id),
                )
            kb = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("📸 Portföye Fotoğraf Ekle", callback_data=f"mm:add:{prop_id}")],
                    [InlineKeyboardButton("📹 Özel Fotoğraf / Ham Video At", callback_data=f"creels:start:{prop_id}")],
                    [InlineKeyboardButton("⬅️ Portföye Dön", callback_data=f"prop:view:{prop_id}")],
                ]
            )
            await _safe_edit_or_send(
                query,
                f"⚠️ <b>{prop['code']}</b> portföyünde kayıtlı fotoğraf/video yok!\n\n"
                "Reels üretebilmek için önce fotoğraf ekleyin (veya tek seferlik özel medya yükleyin). "
                "Portföy sahibine <b>\"Fotoğraf Eklenecek\"</b> görevi kaydedildi.",
                context=context,
                reply_markup=kb,
                parse_mode=ParseMode.HTML,
            )
            return True
        active_theme = context.user_data.get("reels_theme", DEFAULT_THEME)
        music_choice = context.user_data.get("reels_music", "default")
        if music_choice == "mute":
            music_label = ui_t(lang, "🔇 Sessiz", "🔇 Stumm")
        elif str(music_choice).isdigit():
            tr_obj = db.get_music_track(int(music_choice))
            music_label = f"🎵 {tr_obj['title'][:22]}" if tr_obj else ui_t(lang, "🎵 Varsayılan", "🎵 Standard")
        else:
            def_tr = db.get_default_music_track()
            music_label = f"🎵 {def_tr['title'][:22]}" if def_tr else ui_t(lang, "🎵 Varsayılan / Sessiz", "🎵 Standard / Stumm")
        theme_row = [
            InlineKeyboardButton(
                f"{'✅ ' if active_theme == 'editorial_dark' else ''}🏛 Lüks",
                callback_data=f"rtheme:{prop_id}:editorial_dark",
            ),
            InlineKeyboardButton(
                f"{'✅ ' if active_theme == 'minimal_cream' else ''}🤍 Mimari",
                callback_data=f"rtheme:{prop_id}:minimal_cream",
            ),
            InlineKeyboardButton(
                f"{'✅ ' if active_theme == 'investment_navy' else ''}🎯 Yatırım",
                callback_data=f"rtheme:{prop_id}:investment_navy",
            ),
        ]
        kb = InlineKeyboardMarkup(
            [
                theme_row,
                [InlineKeyboardButton(f"🎵 Fon Müziği: {music_label}", callback_data=f"rmusic:menu:{prop_id}")],
                [InlineKeyboardButton("🎯 Fotoğraf Seç & Sırala", callback_data=f"rpick:open:{prop_id}")],
                [InlineKeyboardButton("📹 Özel Fotoğraf / Ham Video At", callback_data=f"creels:start:{prop_id}")],
                [InlineKeyboardButton("⚡ Hızlı Reels (WC/Kiler Hariç)", callback_data=f"rquick:{prop_id}")],
                [InlineKeyboardButton("⬅️ Portföye Dön", callback_data=f"prop:view:{prop_id}")],
            ]
        )
        theme_name = THEMES.get(active_theme, THEMES[DEFAULT_THEME])["name"]
        await _safe_edit_or_send(
            query,
            ui_t(
                lang,
                f"🎬 <b>{prop['code']} — Reels Stüdyosu</b>\n"
                f"Aktif Tema: <b>{theme_name}</b> | Müzik: <b>{music_label}</b>\n\n"
                "• Yeni sinematik kurgu: <b>Intro Kapak → Temiz Oda Kareleri → Marka Outro</b> (yumuşak geçişli).\n"
                "• <b>Fotoğraf Seç & Sırala:</b> Sadece istediğiniz kareleri, istediğiniz sırayla seçin.\n"
                "• <b>Hızlı Reels:</b> WC ve Kiler'i otomatik hariç tutar.",
                f"🎬 <b>{prop['code']} — Reels-Studio</b>\n"
                f"Aktives Theme: <b>{theme_name}</b> | Musik: <b>{music_label}</b>\n\n"
                "• Schnitt: <b>Intro-Cover → Raumaufnahmen → Marken-Outro</b>.\n"
                "• <b>Fotos wählen & sortieren:</b> Reihenfolge frei festlegen.\n"
                "• <b>Quick-Reels:</b> Schließt WC & Abstellraum automatisch aus.",
            ),
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("rmusic:menu:"):
        prop_id = int(data.split(":")[2])
        tracks = db.list_music_tracks(limit=20)
        cur = context.user_data.get("reels_music", "default")
        rows: List[List[InlineKeyboardButton]] = [
            [
                InlineKeyboardButton(
                    f"{'✅ ' if cur == 'default' else ''}🔊 Varsayılan Müziği Kullan",
                    callback_data=f"rmusic:set:{prop_id}:default",
                ),
                InlineKeyboardButton(
                    f"{'✅ ' if cur == 'mute' else ''}🔇 Müziği Kapat (Sessiz)",
                    callback_data=f"rmusic:set:{prop_id}:mute",
                ),
            ]
        ]
        for tr in tracks:
            sel = "✅ " if str(cur) == str(tr["id"]) else ("⭐ " if tr.get("is_default") else "🎵 ")
            dur_s = f" ({tr['duration']}s)" if tr.get("duration") else ""
            rows.append([InlineKeyboardButton(f"{sel}{tr['title'][:34]}{dur_s}", callback_data=f"rmusic:set:{prop_id}:{tr['id']}")])
        rows.append([InlineKeyboardButton("⬅️ Reels Menüsüne Dön", callback_data=f"prop:reels:{prop_id}")])
        note = (
            ui_t(lang, "🎵 <b>Reels Fon Müziği Seçin</b>\n", "🎵 <b>Reels-Hintergrundmusik wählen</b>\n")
            + (
                ui_t(
                    lang,
                    "\n<i>Henüz müzik eklenmemiş. Müzik kanalınızda MP3 paylaşarak veya Admin → Müzikler menüsünden ekleyebilirsiniz.</i>",
                    "\n<i>Noch keine Titel vorhanden. MP3 im Musik-Kanal teilen oder über Admin → Musik hinzufügen.</i>",
                )
                if not tracks
                else ui_t(lang, "\n<i>Kanalınızdaki telifsiz parçalardan seçebilirsiniz:</i>", "\n<i>Aus Ihren lizenzfreien Titeln wählen:</i>")
            )
        )
        await _safe_edit_or_send(query, note, context=context, reply_markup=InlineKeyboardMarkup(rows), parse_mode=ParseMode.HTML)
        return True

    if data.startswith("rmusic:set:"):
        _, _, prop_id_s, choice = data.split(":")
        prop_id = int(prop_id_s)
        context.user_data["reels_music"] = choice
        media = db.get_property_media(prop_id)
        prop = db.get_property(prop_id)
        if prop:
            return await handle_studio_callbacks(query, f"prop:reels:{prop_id}", update, context)
        return True

    if data.startswith("rpick:open:"):
        prop_id = int(data.split(":")[2])
        media = db.get_property_media(prop_id)
        photos = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        if not photos:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="⚠️ Bu portföyde kayıtlı fotoğraf yok. '📹 Özel Fotoğraf / Ham Video At' seçeneğini kullanabilirsiniz.",
            )
            return True
        context.user_data[f"rpick_{prop_id}"] = []
        await query.edit_message_text(
            ui_t(
                lang,
                "🎯 <b>Reels Fotoğraf Seçimi & Sıralama</b>\n\n"
                "Videoda görünmesini istediğiniz kareleri <b>istediğiniz sırayla</b> tıklayın (1️⃣, 2️⃣, 3️⃣...):",
                "🎯 <b>Reels-Fotoauswahl & Reihenfolge</b>\n\n"
                "Tippen Sie die gewünschten Fotos in Ihrer <b>gewünschten Reihenfolge</b> an (1️⃣, 2️⃣, 3️⃣...):",
            ),
            reply_markup=_reels_picker_keyboard(prop_id, photos, [], lang=lang),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("rpick:toggle:"):
        _, _, prop_id_s, mid_s = data.split(":")
        prop_id, mid = int(prop_id_s), int(mid_s)
        selected: List[int] = context.user_data.setdefault(f"rpick_{prop_id}", [])
        if mid in selected:
            selected.remove(mid)
        else:
            selected.append(mid)
        media = db.get_property_media(prop_id)
        photos = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        await query.edit_message_reply_markup(reply_markup=_reels_picker_keyboard(prop_id, photos, selected, lang=lang))
        return True

    if data.startswith("rpick:clear:"):
        prop_id = int(data.split(":")[2])
        context.user_data[f"rpick_{prop_id}"] = []
        media = db.get_property_media(prop_id)
        photos = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        await query.edit_message_reply_markup(reply_markup=_reels_picker_keyboard(prop_id, photos, [], lang=lang))
        return True

    if data.startswith("rpick:go:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        selected_ids: List[int] = context.user_data.get(f"rpick_{prop_id}", [])
        if not prop or not selected_ids:
            return True
        rows = [r for r in db.get_media_by_ids(selected_ids) if has_media_source(r)]
        status_msg = await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=f"🎬 Seçtiğiniz sırayla ({len(rows)} kare) Reels hazırlanıyor...",
        )
        tmp_dir = None
        reels_path = None
        try:
            tmp_dir, dl_items = await download_media_to_temp(context.bot, rows)
            if not dl_items:
                raise RuntimeError("Fotoğraflar Telegram'dan indirilemedi.")
            items = [(p, r.get("room_label", "")) for r, p in dl_items]
            reels_theme = context.user_data.get("reels_theme", DEFAULT_THEME)
            music_choice = context.user_data.get("reels_music", "default")
            music_path, mute_music = await resolve_reels_music_to_temp(context.bot, music_choice, db, tmp_dir)
            reels_path = await asyncio.to_thread(
                generate_reels_from_photos, prop, items, theme=reels_theme, music_path=music_path, mute=mute_music
            )
            m_v = await context.bot.send_video(
                chat_id=query.message.chat_id,
                video=reels_path.read_bytes(),
                caption=f"🎬 {prop['code']} — Seçtiğiniz Sırayla Hazırlanan Reels!",
                supports_streaming=True,
            )
            _track_msg(context, m_v.message_id)
            pack = generate_social_pack(prop)
            await archive_processed_media(
                context.bot,
                prop,
                "reels",
                extra_caption=pack["instagram"],
                sent_file_id=m_v.video.file_id if m_v.video else "",
            )
            await status_msg.delete()
        except Exception as exc:
            logger.exception("Seçmeli Reels hatası")
            await status_msg.edit_text(f"❌ Reels üretilirken hata oluştu: {exc}")
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            if reels_path:
                cleanup_paths(reels_path)
        return True

    if data.startswith("rquick:"):
        prop_id = int(data.split(":")[1])
        prop = db.get_property(prop_id)
        media = db.get_property_media(prop_id)
        videos = [m for m in media if m["media_type"] == "video" and has_media_source(m)]
        photo_rows = [
            m
            for m in media
            if m["media_type"] == "photo"
            and has_media_source(m)
            and (m.get("room_label") or "").strip().lower() not in EXCLUDED_QUICK_REELS_ROOMS
        ]
        if not photo_rows:
            photo_rows = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]

        if not prop or (not photo_rows and not videos):
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="⚠️ Hızlı Reels için portföyde fotoğraf veya video olmalı.",
            )
            return True

        status_msg = await context.bot.send_message(
            chat_id=query.message.chat_id,
            text="🎬 Hızlı Reels hazırlanıyor... (10-25 saniye sürebilir)",
        )
        tmp_dir = None
        reels_path = None
        try:
            reels_theme = context.user_data.get("reels_theme", DEFAULT_THEME)
            music_choice = context.user_data.get("reels_music", "default")
            if videos:
                tmp_dir, dl_items = await download_media_to_temp(context.bot, [videos[0]])
                if not dl_items:
                    raise RuntimeError("Video Telegram'dan indirilemedi.")
                music_path, mute_music = await resolve_reels_music_to_temp(context.bot, music_choice, db, tmp_dir)
                reels_path = await asyncio.to_thread(
                    generate_reels_from_video, prop, dl_items[0][1], theme=reels_theme, music_path=music_path, mute=mute_music
                )
            else:
                tmp_dir, dl_items = await download_media_to_temp(context.bot, photo_rows[:9])
                if not dl_items:
                    raise RuntimeError("Fotoğraflar Telegram'dan indirilemedi.")
                items = [(p, r.get("room_label", "")) for r, p in dl_items]
                music_path, mute_music = await resolve_reels_music_to_temp(context.bot, music_choice, db, tmp_dir)
                reels_path = await asyncio.to_thread(
                    generate_reels_from_photos, prop, items, theme=reels_theme, music_path=music_path, mute=mute_music
                )

            m_v = await context.bot.send_video(
                chat_id=query.message.chat_id,
                video=reels_path.read_bytes(),
                caption=f"🎬 {prop['code']} — Paylaşıma Hazır Instagram Reels / Shorts!",
                supports_streaming=True,
            )
            _track_msg(context, m_v.message_id)
            pack = generate_social_pack(prop)
            await archive_processed_media(
                context.bot,
                prop,
                "reels",
                extra_caption=pack["instagram"],
                sent_file_id=m_v.video.file_id if m_v.video else "",
            )
            await status_msg.delete()
        except Exception as exc:
            logger.exception("Hızlı Reels hatası")
            await status_msg.edit_text(f"❌ Reels üretilirken hata oluştu: {exc}")
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            if reels_path:
                cleanup_paths(reels_path)
        return True

    return False
