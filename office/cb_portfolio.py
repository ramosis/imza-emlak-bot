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
from office.ui import (
    _clear_chat_history,
    _main_menu_keyboard,
    _property_actions_keyboard,
    _safe_edit_or_send,
    _track_msg,
    cmd_start,
)

async def handle_portfolio_callbacks(query, data: str, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if data == "menu:home":
        await cmd_start(update, context)
        return True

    if data == "menu:clear_chat":
        chat_id = query.message.chat_id
        await _clear_chat_history(context.bot, chat_id, context, last_message_id=query.message.message_id)
        fresh = await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"🧹 Sohbet temizlendi!\n\n"
                f"🏢 <b>{settings.office_name} — Ofis Danışman Paneli</b>"
            ),
            reply_markup=_main_menu_keyboard(query.from_user.id),
            parse_mode=ParseMode.HTML,
        )
        _track_msg(context, fresh.message_id)
        return True

    if data.startswith("menu:list_props"):
        parts = data.split(":")
        status_filter = parts[2] if len(parts) > 2 else "aktif"
        db_status = None if status_filter == "all" else status_filter
        props = db.list_properties(status=db_status, limit=20)

        filter_row1 = [
            InlineKeyboardButton("🟢 Aktif", callback_data="menu:list_props:aktif"),
            InlineKeyboardButton("🟡 Opsiyonlu", callback_data="menu:list_props:opsiyonlu"),
            InlineKeyboardButton("🔴 Satılan", callback_data="menu:list_props:satildi"),
        ]
        filter_row2 = [
            InlineKeyboardButton("⚪ Pasif", callback_data="menu:list_props:pasif"),
            InlineKeyboardButton("📋 Tümü", callback_data="menu:list_props:all"),
        ]
        buttons = [filter_row1, filter_row2]
        for p in props:
            buttons.append(
                [
                    InlineKeyboardButton(
                        f"{p['code']} • {p['district']} {p['rooms'] or p['property_type']} • {format_price(p['price'])}",
                        callback_data=f"prop:view:{p['id']}",
                    )
                ]
            )
        buttons.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")])
        title_map = {"aktif": "🟢 Aktif", "opsiyonlu": "🟡 Opsiyonlu", "satildi": "🔴 Satılan", "pasif": "⚪ Pasif", "all": "📋 Tüm"}
        await query.edit_message_text(
            f"📋 <b>{title_map.get(status_filter, status_filter)} Portföyler ({len(props)})</b>\nFiltre seçin veya detayı açın:",
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data == "menu:list_reqs":
        reqs = db.list_client_requests(limit=20)
        if not reqs:
            kb = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("➕ Yeni Müşteri Talebi Ekle", callback_data="menu:add_req")],
                    [InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")],
                ]
            )
            await query.edit_message_text("🎯 Henüz aktif müşteri talebi yok.", reply_markup=kb)
            return True
        buttons = [[InlineKeyboardButton("➕ Yeni Müşteri Talebi Ekle", callback_data="menu:add_req")]]
        for r in reqs:
            budget = format_price(r["max_price"]) if r["max_price"] else "Sınırsız"
            ptype = r.get("property_type") or ""
            buttons.append(
                [
                    InlineKeyboardButton(
                        f"👤 {r['client_name']} • {listing_label(r['listing_type'])} {ptype} • {budget}",
                        callback_data=f"req:view:{r['id']}",
                    )
                ]
            )
        buttons.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")])
        await query.edit_message_text(
            f"🎯 <b>Açık Müşteri Talepleri ({len(reqs)})</b>\nDetay, eşleşme veya kapatmak için tıklayın:",
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("req:view:"):
        req_id = int(data.split(":")[2])
        r = db.get_client_request(req_id)
        if not r or not r.get("active"):
            await query.edit_message_text("Bu talep bulunamadı veya kapatılmış.", reply_markup=_main_menu_keyboard(query.from_user.id))
            return True
        uid = query.from_user.id
        can_close = db.is_admin(uid) or (r.get("created_by") and int(r["created_by"]) == uid)
        rows = [[InlineKeyboardButton("🏠 Uyan Portföyleri Gör", callback_data=f"req:matches:{req_id}")]]
        if can_close:
            rows.append([InlineKeyboardButton("✅ Talebi Kapat", callback_data=f"req:close:{req_id}")])
        rows.append([InlineKeyboardButton("⬅️ Açık Talepler", callback_data="menu:list_reqs")])
        loc = " / ".join(p for p in [r.get("city"), r.get("district"), r.get("neighborhood")] if p) or "Farketmez"
        budget = format_price(r["max_price"]) if r["max_price"] else "Sınırsız"
        src = "🤖 Müşteri Botu" if r["source"] == "customer_bot" else "🏢 Ofis"
        await query.edit_message_text(
            f"🎯 <b>Müşteri Talebi #{req_id}</b> [{src}]\n\n"
            f"👤 <b>{r['client_name']}</b>\n"
            f"📞 {r['phone'] or '-'}\n"
            f"🏷 {listing_label(r['listing_type'])} {r.get('property_type') or 'Farketmez'}\n"
            f"📍 {loc} | 🛏 {r['rooms'] or 'Farketmez'}\n"
            f"💰 Maks. Bütçe: <b>{budget}</b>",
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("req:matches:"):
        req_id = int(data.split(":")[2])
        r = db.get_client_request(req_id)
        if not r:
            return True
        props = db.find_matching_properties(r)
        if not props:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="🏠 Şu an bu talebe uyan aktif portföy bulunamadı.",
            )
            return True
        buttons = [
            [
                InlineKeyboardButton(
                    f"{p['code']} | {p['district']} {p['rooms'] or p['property_type']} | {format_price(p['price'])}",
                    callback_data=f"prop:view:{p['id']}",
                )
            ]
            for p in props[:10]
        ]
        buttons.append([InlineKeyboardButton("⬅️ Talebe Dön", callback_data=f"req:view:{req_id}")])
        await query.edit_message_text(
            f"🏠 <b>{r['client_name']}</b> talebine uyan {len(props)} portföy:",
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("req:close:"):
        req_id = int(data.split(":")[2])
        r = db.get_client_request(req_id)
        uid = query.from_user.id
        if not r:
            return True
        if not (db.is_admin(uid) or (r.get("created_by") and int(r["created_by"]) == uid)):
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="⛔ Bu talebi sadece kaydeden danışman veya yönetici kapatabilir.",
            )
            return True
        db.close_client_request(req_id)
        await query.edit_message_text(
            f"✅ <b>{r['client_name']}</b> talebi kapatıldı.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Açık Talepler", callback_data="menu:list_reqs")]]),
            parse_mode=ParseMode.HTML,
        )
        return True

    # -------------------- SATICI / KİRALAYAN BAŞVURULARI --------------------
    if data == "menu:seller_leads":
        leads = db.list_seller_leads(only_open=True, limit=20)
        if not leads:
            await query.edit_message_text(
                "🤝 Şu an açık satıcı/kiralayan başvurusu yok.",
                reply_markup=_main_menu_keyboard(query.from_user.id),
            )
            return True
        buttons = [
            [
                InlineKeyboardButton(
                    f"🤝 {l['name']} | {listing_label(l['listing_type'])} | {l['district'] or '-'}",
                    callback_data=f"slead:view:{l['id']}",
                )
            ]
            for l in leads
        ]
        buttons.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")])
        await query.edit_message_text(
            f"🤝 <b>Satıcı / Kiralayan Başvuruları ({len(leads)})</b>\nDetay için seçin:",
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("slead:view:"):
        lead_id = int(data.split(":")[2])
        l = db.get_seller_lead(lead_id)
        if not l:
            return True
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("➕ Portföye Çevir", callback_data=f"convert:slead:{lead_id}")],
                [InlineKeyboardButton("✅ Arandı / Başvuruyu Kapat", callback_data=f"slead:close:{lead_id}")],
                [InlineKeyboardButton("⬅️ Başvurular", callback_data="menu:seller_leads")],
            ]
        )
        await query.edit_message_text(
            f"🤝 <b>Satıcı / Kiralayan Başvurusu #{lead_id}</b>\n\n"
            f"👤 <b>{l['name']}</b>\n"
            f"📞 {l['phone'] or '-'}\n"
            f"🏷 {listing_label(l['listing_type'])} | 📍 {l['district'] or '-'}\n"
            f"📝 {l['details'] or '-'}\n"
            f"🕒 {l['created_at'][:16].replace('T', ' ')}",
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("slead:close:"):
        lead_id = int(data.split(":")[2])
        db.update_seller_lead_status(lead_id, "kapali")
        await query.edit_message_text(
            "✅ Başvuru kapatıldı.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Başvurular", callback_data="menu:seller_leads")]]),
        )
        return True


    if data.startswith("prop:view:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            await _safe_edit_or_send(query, "Portföy bulunamadı.", context=context, reply_markup=_main_menu_keyboard(query.from_user.id))
            return True
        media = db.get_property_media(prop_id)
        cover_rows = [m for m in media if m.get("is_cover")]
        cover_label = (cover_rows[0].get("room_label") or "Genel") if cover_rows else ("İlk Kare" if media else "Yok")
        card = (
            f"{format_property_card(prop, include_owner=True)}\n\n"
            f"📸 Medya: <b>{len(media)}</b> | ⭐ Kapak: <b>{cover_label}</b>"
        )
        await _safe_edit_or_send(
            query,
            card,
            context=context,
            reply_markup=_property_actions_keyboard(prop_id, query.from_user.id),
            parse_mode=ParseMode.HTML,
        )
        return True

    # -------------------- ADMİN ONAYLI PORTFÖY SİLME --------------------
    if data.startswith("prop:del_confirm:"):
        if not db.is_admin(query.from_user.id):
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="⛔ Portföyü sadece yönetici (Admin) kalıcı olarak silebilir.",
            )
            return True
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            await _safe_edit_or_send(query, "Portföy bulunamadı.", context=context, reply_markup=_main_menu_keyboard(query.from_user.id))
            return True
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Evet, Kalıcı Sil", callback_data=f"prop:del_exec:{prop_id}")],
                [InlineKeyboardButton("⚪ Silme, Pasife Al", callback_data=f"prop:set_status:{prop_id}:pasif")],
                [InlineKeyboardButton("❌ Vazgeç", callback_data=f"prop:view:{prop_id}")],
            ]
        )
        await _safe_edit_or_send(
            query,
            f"⚠️ <b>{prop['code']} — {prop['title']}</b> portföyünü kalıcı olarak silmek istediğinize emin misiniz?\n\n"
            "<i>Bu işlem geri alınamaz. İsterseniz silmek yerine pasife alabilirsiniz.</i>",
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("prop:del_exec:"):
        if not db.is_admin(query.from_user.id):
            return True
        prop_id = int(data.split(":")[2])
        deleted = db.delete_property(prop_id)
        if not deleted:
            await _safe_edit_or_send(query, "Portföy zaten silinmiş.", context=context, reply_markup=_main_menu_keyboard(query.from_user.id))
            return True
        prop_dir = MEDIA_DIR / deleted["code"]
        if prop_dir.exists():
            shutil.rmtree(prop_dir, ignore_errors=True)
        await _safe_edit_or_send(
            query,
            f"🗑 <b>{deleted['code']} — {deleted['title']}</b> portföyü kalıcı olarak silindi.",
            context=context,
            reply_markup=_main_menu_keyboard(query.from_user.id),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("prop:del_req:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return True
        reasons = ["Hatalı kayıt", "Mal sahibi vazgeçti", "Başka ofis sattı", "Mükerrer ilan"]
        rows = [
            [InlineKeyboardButton(f"📝 {r}", callback_data=f"delreq:send:{prop_id}:{r}")]
            for r in reasons
        ]
        rows.append([InlineKeyboardButton("❌ Vazgeç", callback_data=f"prop:view:{prop_id}")])
        await _safe_edit_or_send(
            query,
            f"🗑 <b>{prop['code']} — Silme Talebi</b>\n\n"
            "Portföy silme işlemi yönetici onayı gerektirir. Lütfen silme sebebini seçin:",
            context=context,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return True


    if data.startswith("prop:texts:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return True
        pack = generate_social_pack(prop)
        chat_id = query.message.chat_id
        warn_prefix = (
            "⚠️ <i>Hatırlatma: Sosyal medyada paylaşmadan önce portföy kartındaki <b>✏️ Düzenle</b> menüsünden EİDS kodu veya doğrulanmış ilan linkini eklemeniz mevzuat açısından önemlidir.</i>\n\n"
            if pack.get("eids_warning")
            else ""
        )
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"{warn_prefix}📸 <b>INSTAGRAM POST / REELS AÇIKLAMASI</b>\n\n<code>{pack['instagram']}</code>",
            parse_mode=ParseMode.HTML,
        )
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"💬 <b>WHATSAPP MÜŞTERİ PAYLAŞIM METNİ</b>\n\n<code>{pack['whatsapp']}</code>",
            parse_mode=ParseMode.HTML,
        )
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"🌐 <b>İLAN SİTESİ (SAHİBİNDEN / HEPSİEMLAK) METNİ</b>\n\n<code>{pack['portal']}</code>",
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("prop:pub_menu:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return True
        hist = db.list_property_publish_history(prop_id)
        hist_txt = "\n".join(
            f"• {h['platform']}: <b>{h['status']}</b>" + (f" ({h['error_msg'][:45]})" if h.get("error_msg") else "")
            for h in hist[:6]
        ) or "<i>Henüz yayın kaydı yok.</i>"
        wa_today = db.count_whatsapp_sent_today()
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🚀 Tümü (IG + FB + WA Kanal)", callback_data=f"prop:pub_do:{prop_id}:all")],
                [
                    InlineKeyboardButton("📸 Instagram", callback_data=f"prop:pub_do:{prop_id}:instagram"),
                    InlineKeyboardButton("📘 Facebook", callback_data=f"prop:pub_do:{prop_id}:facebook"),
                ],
                [
                    InlineKeyboardButton("💬 WhatsApp Kanal", callback_data=f"prop:pub_do:{prop_id}:whatsapp"),
                    InlineKeyboardButton("🎵 TikTok", callback_data=f"prop:pub_do:{prop_id}:tiktok"),
                ],
                [InlineKeyboardButton("⬅️ Portföy Kartına Dön", callback_data=f"prop:view:{prop_id}")],
            ]
        )
        await _safe_edit_or_send(
            query,
            f"📣 <b>Sosyal Medya & WhatsApp Yayın Kuyruğu ({prop['code']})</b>\n\n"
            f"Bugünkü WhatsApp Kanal gönderimi: <b>{wa_today}/50</b>\n\n"
            f"<b>Son Durumlar:</b>\n{hist_txt}",
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return True

    if data.startswith("prop:pub_do:"):
        _, _, pid_s, plat = data.split(":")
        prop_id = int(pid_s)
        prop = db.get_property(prop_id)
        if not prop:
            return True
        plats = ["instagram", "facebook", "whatsapp"] if plat == "all" else [plat]
        queued = db.enqueue_publish(prop_id, plats)
        await _safe_edit_or_send(
            query,
            f"✅ <b>{prop['code']}</b> için <b>{', '.join(q['platform'] for q in queued)}</b> yayın kuyruğuna eklendi.\n"
            "<i>Arka plan servisi 30 sn içinde işleyip sonucu kaydedecektir.</i>",
            context=context,
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("🔄 Durumu Kontrol Et", callback_data=f"prop:pub_menu:{prop_id}")],
                    [InlineKeyboardButton("⬅️ Portföy Kartına Dön", callback_data=f"prop:view:{prop_id}")],
                ]
            ),
            parse_mode=ParseMode.HTML,
        )
        return True

    if data == "menu:photo_tasks":
        tasks = db.list_photo_tasks(query.from_user.id)
        if not tasks:
            await _safe_edit_or_send(
                query,
                "✅ Bekleyen fotoğraf ekleme görevi yok!",
                context=context,
                reply_markup=_main_menu_keyboard(query.from_user.id),
            )
            return True
        rows = []
        for t in tasks[:20]:
            ag = db.get_agent(int(t["assigned_to"]))
            who = ag["full_name"] if ag else str(t["assigned_to"])
            rows.append(
                [
                    InlineKeyboardButton(
                        f"📸 {t['property_code']} — {t['property_title'][:26]} ({who})",
                        callback_data=f"prop:view:{t['property_id']}",
                    )
                ]
            )
        rows.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")])
        await _safe_edit_or_send(
            query,
            f"📸 <b>Fotoğraf Bekleyen Portföyler ({len(tasks)})</b>\n"
            "<i>Fotoğraf yüklendiğinde veya portföy pasife/silinmeye alındığında görev otomatik kapanır.</i>",
            context=context,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return True


    if data.startswith("prop:edit_menu:"):
        prop_id = int(data.split(":")[2])
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("💰 Fiyatı Güncelle", callback_data=f"pedit:price:{prop_id}"),
                    InlineKeyboardButton("📌 Başlığı Güncelle", callback_data=f"pedit:title:{prop_id}"),
                ],
                [
                    InlineKeyboardButton("✨ Özellikler", callback_data=f"pedit:features:{prop_id}"),
                    InlineKeyboardButton("📝 Açıklama", callback_data=f"pedit:description:{prop_id}"),
                ],
                [
                    InlineKeyboardButton("🔒 Mal Sahibi / Not", callback_data=f"pedit:owner_notes:{prop_id}"),
                    InlineKeyboardButton("📍 Konum Pin", callback_data=f"pedit:location:{prop_id}"),
                ],
                [
                    InlineKeyboardButton("🛡 EİDS Kodu", callback_data=f"pedit:eids_code:{prop_id}"),
                    InlineKeyboardButton("🔗 İlan Linki", callback_data=f"pedit:portal_url:{prop_id}"),
                ],
                [InlineKeyboardButton("⬅️ Portföye Dön", callback_data=f"prop:view:{prop_id}")],
            ]
        )
        await _safe_edit_or_send(query, "✏️ Hangisini güncellemek istersiniz?", context=context, reply_markup=kb)
        return True


    if data.startswith("prop:matches:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return True
        matches = db.find_matching_requests(prop)
        if not matches:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=f"🎯 <b>{prop['code']}</b> için şu an eşleşen müşteri talebi yok.",
                parse_mode=ParseMode.HTML,
            )
            return True
        lines = [f"🎯 <b>{prop['code']} ile Eşleşen Müşteriler ({len(matches)})</b>\n"]
        for m in matches:
            budget = format_price(m["max_price"]) if m["max_price"] else "Sınırsız"
            lines.append(
                f"• <b>{m['client_name']}</b> — 📞 {m['phone'] or 'Bot abonesi'}\n"
                f"  Aranan: {m['district'] or 'Farketmez'} | {m['rooms'] or 'Farketmez'} | Maks: {budget}"
            )
        await context.bot.send_message(
            chat_id=query.message.chat_id, text="\n".join(lines), parse_mode=ParseMode.HTML
        )
        return True

    if data.startswith("prop:status_menu:"):
        prop_id = int(data.split(":")[2])
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🟢 Aktif", callback_data=f"prop:set_status:{prop_id}:aktif"),
                    InlineKeyboardButton("🟡 Opsiyonlu", callback_data=f"prop:set_status:{prop_id}:opsiyonlu"),
                ],
                [
                    InlineKeyboardButton("🔴 Satıldı/Kiralandı", callback_data=f"prop:set_status:{prop_id}:satildi"),
                    InlineKeyboardButton("⚪ Pasif", callback_data=f"prop:set_status:{prop_id}:pasif"),
                ],
                [InlineKeyboardButton("⬅️ Geri", callback_data=f"prop:view:{prop_id}")],
            ]
        )
        await query.edit_message_text("Yeni portföy durumunu seçin:", reply_markup=kb)
        return True

    if data.startswith("prop:set_status:"):
        _, _, prop_id_str, new_status = data.split(":")
        prop_id = int(prop_id_str)
        db.update_property_status(prop_id, new_status)
        prop = db.get_property(prop_id)
        if prop:
            kb = _property_actions_keyboard(prop_id, query.from_user.id)
            if new_status == "satildi":
                sold_btn = InlineKeyboardButton(
                    '🏆 "SATILDI / KİRALANDI" Paylaşım Kartı Üret',
                    callback_data=f"img:sold:{prop_id}:editorial_dark",
                )
                kb = InlineKeyboardMarkup([[sold_btn], *kb.inline_keyboard])
            await _safe_edit_or_send(
                query,
                format_property_card(prop, include_owner=True),
                context=context,
                reply_markup=kb,
                parse_mode=ParseMode.HTML,
            )
        return True
    return False
