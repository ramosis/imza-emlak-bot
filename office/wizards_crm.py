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
    ASSIGN_REGIONS_TEXT,
    F_OWNER,
    F_PHONE,
    F_PRICE,
    F_PTYPE,
    F_REMINDER,
    F_STATUS,
    F_URL_OR_DIST,
    LAND_TYPES,
    REG_NAME,
    REG_PHONE,
    R_LISTING_TYPE,
    R_LOCATION,
    R_MAX_PRICE,
    R_NAME,
    R_PHONE,
    R_PROP_TYPE,
    R_ROOMS,
    SEARCH_QUERY,
    _cancel_kb,
    _main_menu_keyboard,
)

# -------------------- DANIŞMAN KAYIT SİHİRBAZI --------------------

async def reg_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    await query.edit_message_text(
        "📝 <b>Danışman Kaydı</b>\n\n1/2 — Adınız ve Soyadınız:",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return REG_NAME


async def reg_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["reg_name"] = update.message.text.strip()
    await update.message.reply_text("2/2 — Telefon numaranız:", reply_markup=_cancel_kb())
    return REG_PHONE


async def reg_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.effective_user
    full_name = context.user_data.pop("reg_name", user.full_name if user else "Danışman")
    phone = update.message.text.strip()
    ag = db.upsert_agent_request(user.id, full_name, phone)

    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Onayla (Yetki Ver)", callback_data=f"adm:approve:{user.id}"),
                InlineKeyboardButton("❌ Reddet", callback_data=f"adm:revoke:{user.id}"),
            ]
        ]
    )
    await notify_admins(
        context.bot,
        f"👤 <b>YENİ DANIŞMAN KAYIT İSTEĞİ</b>\n\n"
        f"Ad Soyad: <b>{ag['full_name']}</b>\n"
        f"Telefon: {ag['phone']}\n"
        f"Telegram ID: <code>{user.id}</code>",
        reply_markup=kb,
    )
    await update.message.reply_text(
        "✅ Kayıt isteğiniz yöneticiye iletildi! Onaylandığında buradan bildirim alacaksınız."
    )
    return ConversationHandler.END


# -------------------- FSBO & TAKİP CRM SİHİRBAZI --------------------

async def fsbo_add_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["new_fsbo"] = {"created_by": query.from_user.id}
    await query.edit_message_text(
        "📞 <b>Yeni FSBO / İlan Linki / Eski Müşteri Kaydı</b>\n\n"
        "1/7 — Sahibinden/Hepsiemlak <b>ilan linkini</b> veya <b>bölge/mahalle</b> adını yazın:",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return F_URL_OR_DIST


async def fsbo_url_or_dist(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    if val.startswith("http://") or val.startswith("https://") or "sahibinden" in val.lower() or "hepsiemlak" in val.lower():
        norm_url = normalize_listing_url(val)
        portal, ext_id = extract_portal_and_id(norm_url)
        context.user_data["new_fsbo"]["listing_url"] = norm_url
        context.user_data["new_fsbo"]["portal"] = portal
        context.user_data["new_fsbo"]["external_id"] = ext_id
        context.user_data["new_fsbo"]["title"] = guess_title_from_url(norm_url)
        context.user_data["new_fsbo"]["district"] = "Kütahya / Merkez"
    else:
        context.user_data["new_fsbo"]["district"] = val
        context.user_data["new_fsbo"]["listing_url"] = ""
    await update.message.reply_text(
        "2/7 — <b>Mal sahibi / Müşteri adı</b>:",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return F_OWNER


async def fsbo_owner(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["new_fsbo"]["owner_name"] = update.message.text.strip()
    await update.message.reply_text(
        "3/7 — <b>Telefon numarası</b> (geçmek için <code>-</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return F_PHONE


async def fsbo_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    context.user_data["new_fsbo"]["phone"] = "" if val == "-" else val
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🏢 Daire", callback_data="fpt:Daire"),
                InlineKeyboardButton("🏡 Villa", callback_data="fpt:Villa"),
            ],
            [
                InlineKeyboardButton("🏗 Arsa", callback_data="fpt:Arsa"),
                InlineKeyboardButton("🌾 Tarla", callback_data="fpt:Tarla"),
            ],
            [
                InlineKeyboardButton("🏪 İşyeri", callback_data="fpt:İşyeri"),
                InlineKeyboardButton("❌ İptal", callback_data="cancel"),
            ],
        ]
    )
    await update.message.reply_text("4/7 — Mülk tipi:", reply_markup=kb)
    return F_PTYPE


async def fsbo_ptype(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["new_fsbo"]["property_type"] = query.data.split(":")[1]
    await query.edit_message_text(
        "5/7 — İlan <b>fiyatı (TL)</b> (örn: 4.5m veya <code>0</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return F_PRICE


async def fsbo_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["new_fsbo"]["price"] = parse_price(update.message.text)
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🆕 Yeni", callback_data="fst:yeni"),
                InlineKeyboardButton("📵 Ulaşılamadı", callback_data="fst:ulasilamadi"),
            ],
            [
                InlineKeyboardButton("🔁 Tekrar Aranacak", callback_data="fst:tekrar_ara"),
                InlineKeyboardButton("🚫 Olumsuz", callback_data="fst:olumsuz"),
            ],
            [
                InlineKeyboardButton("🗂 Eski Müşteri", callback_data="fst:eski_musteri"),
                InlineKeyboardButton("📅 Randevu Alındı", callback_data="fst:randevu"),
            ],
            [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
        ]
    )
    await update.message.reply_text("6/7 — Görüşme / Kayıt durumu:", reply_markup=kb)
    return F_STATUS


async def fsbo_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["new_fsbo"]["status"] = query.data.split(":")[1]
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⏰ 25 Gün Sonra (İlan Süresi Dolarken)", callback_data="frem:25")],
            [
                InlineKeyboardButton("⏰ 3 Gün Sonra", callback_data="frem:3"),
                InlineKeyboardButton("⏰ 15 Gün Sonra", callback_data="frem:15"),
            ],
            [
                InlineKeyboardButton("⏰ 30 Gün Sonra", callback_data="frem:30"),
                InlineKeyboardButton("⏰ 60 Gün Sonra", callback_data="frem:60"),
            ],
            [InlineKeyboardButton("⏭ Hatırlatma Kurma", callback_data="frem:0")],
            [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
        ]
    )
    await query.edit_message_text(
        "7/7 — <b>Otomatik Geri Arama Hatırlatması</b> ne zaman gelsin?",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return F_REMINDER


async def fsbo_finish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    days = int(query.data.split(":")[1])
    context.user_data["new_fsbo"]["next_call_at"] = reminder_iso_from_days(days)
    lead = db.add_fsbo_lead(context.user_data.pop("new_fsbo"))

    rem_text = lead["next_call_at"][:10] if lead["next_call_at"] else "Kurulmadı"
    await query.edit_message_text(
        f"✅ <b>FSBO / Takip Kaydı Eklendi!</b>\n\n"
        f"👤 <b>{lead['owner_name']}</b> ({lead['phone'] or '-'})\n"
        f"🏠 {lead['property_type']} | 💰 {format_price(lead['price']) if lead['price'] else '-'}\n"
        f"📊 Durum: {FSBO_STATUS_LABELS.get(lead['status'], lead['status'])}\n"
        f"⏰ Hatırlatma: <b>{rem_text}</b>\n"
        + (f"🔗 {lead['listing_url']}" if lead["listing_url"] else f"📍 {lead['district']}"),
        reply_markup=_main_menu_keyboard(query.from_user.id),
        parse_mode=ParseMode.HTML,
    )
    return ConversationHandler.END


# -------------------- MÜŞTERİ TALEBİ EKLEME --------------------

async def add_req_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["new_req"] = {"source": "office", "created_by": query.from_user.id}
    await query.edit_message_text(
        "👤 <b>Yeni Müşteri Talebi</b>\n\n1/7 — Müşteri adı soyadı:",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return R_NAME


async def add_req_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["new_req"]["client_name"] = update.message.text.strip()
    await update.message.reply_text(
        "2/7 — Telefon numarası (geçmek için <code>-</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return R_PHONE


async def add_req_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    context.user_data["new_req"]["phone"] = "" if val == "-" else val
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🏷 Satılık Arıyor", callback_data="rlt:satilik"),
                InlineKeyboardButton("🔑 Kiralık Arıyor", callback_data="rlt:kiralik"),
            ],
            [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
        ]
    )
    await update.message.reply_text("3/7 — Ne arıyor?", reply_markup=kb)
    return R_LISTING_TYPE


async def add_req_listing_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["new_req"]["listing_type"] = query.data.split(":")[1]
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🏢 Daire", callback_data="rpt:Daire"),
                InlineKeyboardButton("🏡 Villa", callback_data="rpt:Villa"),
            ],
            [
                InlineKeyboardButton("🏗 Arsa", callback_data="rpt:Arsa"),
                InlineKeyboardButton("🌾 Tarla", callback_data="rpt:Tarla"),
            ],
            [
                InlineKeyboardButton("🏪 İşyeri", callback_data="rpt:İşyeri"),
                InlineKeyboardButton("🌐 Farketmez", callback_data="rpt:Farketmez"),
            ],
            [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
        ]
    )
    await query.edit_message_text("4/7 — Hangi <b>mülk tipini</b> arıyor?", reply_markup=kb, parse_mode=ParseMode.HTML)
    return R_PROP_TYPE


async def add_req_prop_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["new_req"]["property_type"] = query.data.split(":")[1]
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📍 Kütahya / Merkez", callback_data="rloc:Kütahya:Merkez")],
            [
                InlineKeyboardButton("Kütahya (Genel)", callback_data="rloc:Kütahya:Farketmez"),
                InlineKeyboardButton("Eskişehir", callback_data="rloc:Eskişehir:Farketmez"),
            ],
            [
                InlineKeyboardButton("Bursa", callback_data="rloc:Bursa:Farketmez"),
                InlineKeyboardButton("Afyonkarahisar", callback_data="rloc:Afyonkarahisar:Farketmez"),
            ],
            [InlineKeyboardButton("🌐 Bölge Farketmez", callback_data="rloc:Farketmez:Farketmez")],
            [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
        ]
    )
    await query.edit_message_text(
        "5/7 — Aradığı <b>bölgeyi</b> seçin (veya doğrudan ilçe/mahalle adı yazın):",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return R_LOCATION


async def add_req_location_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    _, city, dist = query.data.split(":")
    context.user_data["new_req"]["city"] = "" if city == "Farketmez" else city
    context.user_data["new_req"]["district"] = "" if dist == "Farketmez" else dist

    if context.user_data["new_req"].get("property_type") in LAND_TYPES:
        context.user_data["new_req"]["rooms"] = ""
        await query.edit_message_text(
            "7/7 — Maksimum bütçe (TL, örn: 5m; sınırsızsa <code>0</code>):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return R_MAX_PRICE

    await query.edit_message_text(
        "6/7 — Aradığı oda sayısı (örn: 3+1 veya <code>farketmez</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return R_ROOMS


async def add_req_location_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    context.user_data["new_req"]["district"] = "" if val.lower() == "farketmez" else val
    if context.user_data["new_req"].get("property_type") in LAND_TYPES:
        context.user_data["new_req"]["rooms"] = ""
        await update.message.reply_text(
            "7/7 — Maksimum bütçe (TL, örn: 5m; sınırsızsa <code>0</code>):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return R_MAX_PRICE
    await update.message.reply_text(
        "6/7 — Aradığı oda sayısı (örn: 3+1 veya <code>farketmez</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return R_ROOMS


async def add_req_rooms(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["new_req"]["rooms"] = update.message.text.strip()
    await update.message.reply_text(
        "7/7 — Maksimum bütçe (TL, örn: 10m veya 50bin; sınırsızsa <code>0</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return R_MAX_PRICE


async def add_req_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["new_req"]["max_price"] = parse_price(update.message.text)
    req = db.add_client_request(context.user_data.pop("new_req"))
    matching_props = db.find_matching_properties(req)

    loc = " / ".join(p for p in [req.get("city"), req.get("district")] if p) or "Farketmez"
    msg = (
        f"✅ <b>Müşteri Talebi Kaydedildi!</b>\n\n"
        f"👤 {req['client_name']} ({req['phone'] or '-'})\n"
        f"🏷 {listing_label(req['listing_type'])} {req.get('property_type') or 'Farketmez'}\n"
        f"📍 {loc} | 🛏 {req['rooms'] or 'Farketmez'}\n"
        f"💰 Maks. Bütçe: {format_price(req['max_price']) if req['max_price'] else 'Sınırsız'}\n\n"
        f"🏠 Şu an elimizde bu kritere uyan <b>{len(matching_props)} aktif portföy</b> var!"
    )
    buttons = [
        [
            InlineKeyboardButton(
                f"🏠 {p['code']} | {p['district']} {p['rooms'] or p['property_type']} | {format_price(p['price'])}",
                callback_data=f"prop:view:{p['id']}",
            )
        ]
        for p in matching_props[:5]
    ]
    buttons.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")])
    await update.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=ParseMode.HTML)
    return ConversationHandler.END


# -------------------- PORTFÖY ARAMA --------------------

async def search_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    await query.edit_message_text(
        "🔍 <b>Portföy Arama</b>\n\nİlçe, oda sayısı, kod veya anahtar kelime yazın (örn: <code>Merkez</code>, <code>3+1</code>, <code>EML-1001</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return SEARCH_QUERY


async def search_execute(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    keyword = update.message.text.strip()
    props = db.list_properties(status=None, query=keyword, limit=15)
    if not props:
        await update.message.reply_text(
            f"❌ <b>{keyword}</b> için eşleşen portföy bulunamadı.",
            reply_markup=_main_menu_keyboard(),
            parse_mode=ParseMode.HTML,
        )
        return ConversationHandler.END

    buttons = [
        [
            InlineKeyboardButton(
                f"{p['code']} | {p['district']} {p['rooms']} | {format_price(p['price'])}",
                callback_data=f"prop:view:{p['id']}",
            )
        ]
        for p in props
    ]
    buttons.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")])
    await update.message.reply_text(
        f"🔍 <b>'{keyword}'</b> için {len(props)} portföy bulundu:",
        reply_markup=InlineKeyboardMarkup(buttons),
        parse_mode=ParseMode.HTML,
    )
    return ConversationHandler.END



async def adm_regions_txt_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if not query or not db.is_admin(query.from_user.id):
        return ConversationHandler.END
    await query.answer()
    target_id = int(query.data.split(":")[2])
    context.user_data["assign_reg_uid"] = target_id
    cur = ", ".join(db.get_agent_regions(target_id)) or "Yok"
    await query.edit_message_text(
        f"✍️ <b>Elle Bölge Ata</b>\n\nMevcut: <i>{cur}</i>\n"
        "Atamak istediğiniz mahalle veya ilçeleri virgülle ayırarak yazın (örn: <code>Fuatpaşa, Fatih, Tavşanlı</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return ASSIGN_REGIONS_TEXT


async def adm_regions_txt_save(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    target_id = context.user_data.pop("assign_reg_uid", 0)
    if not target_id or not update.message:
        return ConversationHandler.END
    regs = [x.strip() for x in update.message.text.split(",") if x.strip()]
    db.set_agent_regions(target_id, regs)
    await update.message.reply_text(
        f"✅ Bölgeler kaydedildi: <b>{', '.join(regs) or 'Temizlendi'}</b>",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Danışmana Dön", callback_data=f"adm:agent:{target_id}")]]),
        parse_mode=ParseMode.HTML,
    )
    return ConversationHandler.END


