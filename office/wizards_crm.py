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
from services.normalizer import format_sqm_range, parse_sqm_range
from services.fsbo_scripts import FSBO_STATUS_LABELS, OBJECTION_CARDS, fsbo_status_label, reminder_iso_from_days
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
from services.telegram_media import cleanup_paths, download_media_to_temp, has_media_source

logger = logging.getLogger(__name__)
from office.ui import (
    ASSIGN_REGIONS_TEXT,
    AUTH_NO_INPUT,
    F_OWNER,
    F_PHONE,
    F_PRICE,
    F_PTYPE,
    F_REMINDER,
    F_STATUS,
    F_URL_OR_DIST,
    LAND_TYPES,
    MUSIC_UPLOAD,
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
    _cancel_kb,
    _kb_for,
    _lang_for,
    _main_menu_keyboard,
)

# -------------------- DANIŞMAN KAYIT SİHİRBAZI --------------------

async def reg_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    await query.edit_message_text(
        ui_t(
            lang,
            "📝 <b>Danışman Kaydı</b>\n\n1/2 — Adınız ve Soyadınız:",
            "📝 <b>Berater-Registrierung</b>\n\n1/2 — Ihr Vor- und Nachname:",
        ),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return REG_NAME


async def reg_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    context.user_data["reg_name"] = update.message.text.strip()
    await update.message.reply_text(
        ui_t(lang, "2/2 — Telefon numaranız:", "2/2 — Ihre Telefonnummer:"),
        reply_markup=_cancel_kb(uid),
    )
    return REG_PHONE


async def reg_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.effective_user
    lang = _lang_for(user.id if user else 0)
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
        ui_t(
            lang,
            "✅ Kayıt isteğiniz yöneticiye iletildi! Onaylandığında buradan bildirim alacaksınız.",
            "✅ Ihre Registrierungsanfrage wurde übermittelt! Nach Freigabe erhalten Sie hier eine Benachrichtigung.",
        )
    )
    return ConversationHandler.END


# -------------------- FSBO & TAKİP CRM SİHİRBAZI --------------------

async def fsbo_add_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    context.user_data["new_fsbo"] = {"created_by": uid}
    await query.edit_message_text(
        ui_t(
            lang,
            "📞 <b>Yeni FSBO / İlan Linki / Eski Müşteri Kaydı</b>\n\n"
            "1/7 — Sahibinden/Hepsiemlak <b>ilan linkini</b> veya <b>bölge/mahalle</b> adını yazın:",
            "📞 <b>Neuer FSBO / Inseratslink / Bestandskunde</b>\n\n"
            "1/7 — Sahibinden/Hepsiemlak-<b>Inseratslink</b> oder <b>Stadtteil</b> eingeben:",
        ),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return F_URL_OR_DIST


async def fsbo_url_or_dist(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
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
        ui_t(lang, "2/7 — <b>Mal sahibi / Müşteri adı</b>:", "2/7 — <b>Eigentümer- / Kundenname</b>:"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return F_OWNER


async def fsbo_owner(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    context.user_data["new_fsbo"]["owner_name"] = update.message.text.strip()
    await update.message.reply_text(
        ui_t(
            lang,
            "3/7 — <b>Telefon numarası</b> (geçmek için <code>-</code>):",
            "3/7 — <b>Telefonnummer</b> (<code>-</code> zum Überspringen):",
        ),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return F_PHONE


async def fsbo_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    val = update.message.text.strip()
    context.user_data["new_fsbo"]["phone"] = "" if val == "-" else val
    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🏢 Daire", callback_data="fpt:Daire"),
                    InlineKeyboardButton("🏡 Villa", callback_data="fpt:Villa"),
                ],
                [
                    InlineKeyboardButton("🏠 Müstakil Ev", callback_data="fpt:Müstakil Ev"),
                    InlineKeyboardButton("🏬 Dükkan & Mağaza", callback_data="fpt:Dükkan & Mağaza"),
                ],
                [
                    InlineKeyboardButton("🏪 İş Yeri", callback_data="fpt:İş Yeri"),
                    InlineKeyboardButton("🏗 Arsa", callback_data="fpt:Arsa"),
                ],
                [
                    InlineKeyboardButton("🌾 Tarla", callback_data="fpt:Tarla"),
                    InlineKeyboardButton("🌳 Bağ & Bahçe", callback_data="fpt:Bağ & Bahçe"),
                ],
                [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
            ]
        ),
    )
    await update.message.reply_text(ui_t(lang, "4/7 — Mülk tipi:", "4/7 — Objektart:"), reply_markup=kb)
    return F_PTYPE


async def fsbo_ptype(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    context.user_data["new_fsbo"]["property_type"] = query.data.split(":")[1]
    await query.edit_message_text(
        ui_t(lang, "5/7 — İlan <b>fiyatı (TL)</b> (örn: 4.5m veya <code>0</code>):", "5/7 — <b>Preis (TL)</b> (z.B. 4.5m oder <code>0</code>):"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return F_PRICE


async def fsbo_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    context.user_data["new_fsbo"]["price"] = parse_price(update.message.text)
    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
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
        ),
    )
    await update.message.reply_text(ui_t(lang, "6/7 — Görüşme / Kayıt durumu:", "6/7 — Kontakt- / Eintragsstatus:"), reply_markup=kb)
    return F_STATUS


async def fsbo_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    context.user_data["new_fsbo"]["status"] = query.data.split(":")[1]
    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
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
        ),
    )
    await query.edit_message_text(
        ui_t(
            lang,
            "7/7 — <b>Otomatik Geri Arama Hatırlatması</b> ne zaman gelsin?",
            "7/7 — Wann soll die <b>automatische Rückruferinnerung</b> erscheinen?",
        ),
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return F_REMINDER


async def fsbo_finish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    days = int(query.data.split(":")[1])
    context.user_data["new_fsbo"]["next_call_at"] = reminder_iso_from_days(days)
    lead = db.add_fsbo_lead(context.user_data.pop("new_fsbo"))

    rem_text = lead["next_call_at"][:10] if lead["next_call_at"] else ui_t(lang, "Kurulmadı", "Keine")
    await query.edit_message_text(
        ui_t(lang, "✅ <b>FSBO / Takip Kaydı Eklendi!</b>", "✅ <b>FSBO-Eintrag hinzugefügt!</b>")
        + f"\n\n👤 <b>{lead['owner_name']}</b> ({lead['phone'] or '-'})\n"
        f"🏠 {lead['property_type']} | 💰 {format_price(lead['price']) if lead['price'] else '-'}\n"
        f"📊 {ui_t(lang, 'Durum', 'Status')}: {fsbo_status_label(lead['status'], lang)}\n"
        f"⏰ {ui_t(lang, 'Hatırlatma', 'Erinnerung')}: <b>{rem_text}</b>\n"
        + (f"🔗 {lead['listing_url']}" if lead["listing_url"] else f"📍 {lead['district']}"),
        reply_markup=_main_menu_keyboard(uid),
        parse_mode=ParseMode.HTML,
    )
    return ConversationHandler.END


# -------------------- MÜŞTERİ TALEBİ EKLEME --------------------

async def add_req_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    context.user_data["new_req"] = {"source": "office", "created_by": uid}
    await query.edit_message_text(
        ui_t(lang, "👤 <b>Yeni Müşteri Talebi</b>\n\n1/7 — Müşteri adı soyadı:", "👤 <b>Neues Kundengesuch</b>\n\n1/7 — Kundenname:"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return R_NAME


async def add_req_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    context.user_data["new_req"]["client_name"] = update.message.text.strip()
    await update.message.reply_text(
        ui_t(lang, "2/7 — Telefon numarası (geçmek için <code>-</code>):", "2/7 — Telefonnummer (<code>-</code> zum Überspringen):"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return R_PHONE


async def add_req_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    val = update.message.text.strip()
    context.user_data["new_req"]["phone"] = "" if val == "-" else val
    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🏷 Satılık Arıyor", callback_data="rlt:satilik"),
                    InlineKeyboardButton("🔑 Kiralık Arıyor", callback_data="rlt:kiralik"),
                ],
                [
                    InlineKeyboardButton("🏪 Devren Satılık", callback_data="rlt:devren_satilik"),
                    InlineKeyboardButton("🏪 Devren Kiralık", callback_data="rlt:devren_kiralik"),
                ],
                [InlineKeyboardButton("🏗 Kat Karşılığı", callback_data="rlt:kat_karsiligi")],
                [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
            ]
        ),
    )
    await update.message.reply_text(ui_t(lang, "3/7 — Ne arıyor?", "3/7 — Kauf oder Miete?"), reply_markup=kb)
    return R_LISTING_TYPE


async def add_req_listing_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    context.user_data["new_req"]["listing_type"] = query.data.split(":")[1]
    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🏢 Daire", callback_data="rpt:Daire"),
                    InlineKeyboardButton("🏡 Villa", callback_data="rpt:Villa"),
                ],
                [
                    InlineKeyboardButton("🏠 Müstakil Ev", callback_data="rpt:Müstakil Ev"),
                    InlineKeyboardButton("🏬 Dükkan & Mağaza", callback_data="rpt:Dükkan & Mağaza"),
                ],
                [
                    InlineKeyboardButton("🏪 İş Yeri", callback_data="rpt:İş Yeri"),
                    InlineKeyboardButton("🏗 Arsa", callback_data="rpt:Arsa"),
                ],
                [
                    InlineKeyboardButton("🌾 Tarla", callback_data="rpt:Tarla"),
                    InlineKeyboardButton("🌳 Bağ & Bahçe", callback_data="rpt:Bağ & Bahçe"),
                ],
                [InlineKeyboardButton("🌐 Farketmez", callback_data="rpt:Farketmez")],
                [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
            ]
        ),
    )
    await query.edit_message_text(
        ui_t(lang, "4/7 — Hangi <b>mülk tipini</b> arıyor?", "4/7 — Welche <b>Objektart</b> wird gesucht?"),
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return R_PROP_TYPE


async def add_req_prop_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    context.user_data["new_req"]["property_type"] = query.data.split(":")[1]
    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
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
        ),
    )
    await query.edit_message_text(
        ui_t(
            lang,
            "5/7 — Aradığı <b>bölgeyi</b> seçin (veya doğrudan ilçe/mahalle adı yazın):",
            "5/7 — Gesuchte <b>Lage</b> wählen (oder Bezirk/Stadtteil eingeben):",
        ),
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return R_LOCATION


async def add_req_location_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    _, city, dist = query.data.split(":")
    context.user_data["new_req"]["city"] = "" if city == "Farketmez" else city
    context.user_data["new_req"]["district"] = "" if dist == "Farketmez" else dist

    if context.user_data["new_req"].get("property_type") in LAND_TYPES:
        context.user_data["new_req"]["rooms"] = ""
        await query.edit_message_text(
            ui_t(
                lang,
                "7/8 — İstenen m² aralığı? (örn: <code>300-600</code>, <code>500+</code>, <code>maks 1000</code> veya <code>farketmez</code>):",
                "7/8 — Gewünschte m²-Spanne? (z.B. <code>300-600</code>, <code>500+</code> oder <code>egal</code>):",
            ),
            reply_markup=_cancel_kb(uid),
            parse_mode=ParseMode.HTML,
        )
        return R_SQM

    await query.edit_message_text(
        ui_t(lang, "6/8 — Aradığı oda sayısı (örn: 3+1 veya <code>farketmez</code>):", "6/8 — Zimmeranzahl (z.B. 3+1 oder <code>egal</code>):"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return R_ROOMS


async def add_req_location_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    val = update.message.text.strip()
    context.user_data["new_req"]["district"] = "" if val.lower() in ("farketmez", "egal") else val
    if context.user_data["new_req"].get("property_type") in LAND_TYPES:
        context.user_data["new_req"]["rooms"] = ""
        await update.message.reply_text(
            ui_t(
                lang,
                "7/8 — İstenen m² aralığı? (örn: <code>300-600</code>, <code>500+</code>, <code>maks 1000</code> veya <code>farketmez</code>):",
                "7/8 — Gewünschte m²-Spanne? (z.B. <code>300-600</code>, <code>500+</code> oder <code>egal</code>):",
            ),
            reply_markup=_cancel_kb(uid),
            parse_mode=ParseMode.HTML,
        )
        return R_SQM
    await update.message.reply_text(
        ui_t(lang, "6/8 — Aradığı oda sayısı (örn: 3+1 veya <code>farketmez</code>):", "6/8 — Zimmeranzahl (z.B. 3+1 oder <code>egal</code>):"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return R_ROOMS


async def add_req_rooms(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    val = update.message.text.strip()
    context.user_data["new_req"]["rooms"] = "" if val.lower() in ("egal", "beliebig") else val
    await update.message.reply_text(
        ui_t(
            lang,
            "7/8 — İstenen <b>Net m²</b> aralığı? (örn: <code>90-140</code>, <code>100+</code>, <code>maks 150</code> veya <code>farketmez</code>):",
            "7/8 — Gewünschte <b>Netto-m²</b>? (z.B. <code>90-140</code>, <code>100+</code> oder <code>egal</code>):",
        ),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return R_SQM


async def add_req_sqm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    raw = update.message.text.strip()
    min_s, max_s = parse_sqm_range(raw)
    context.user_data["new_req"]["min_sqm"] = min_s
    context.user_data["new_req"]["max_sqm"] = max_s
    low = raw.lower()
    context.user_data["new_req"]["sqm_mode"] = "gross" if ("brüt" in low or "brut" in low or "brutto" in low) else "net"
    await update.message.reply_text(
        ui_t(lang, "8/8 — Maksimum bütçe (TL, örn: 10m veya 50bin; sınırsızsa <code>0</code>):", "8/8 — Max. Budget (TL, z.B. 10m; <code>0</code> für unbegrenzt):"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return R_MAX_PRICE


async def add_req_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    context.user_data["new_req"]["max_price"] = parse_price(update.message.text)
    req = db.add_client_request(context.user_data.pop("new_req"))
    matching_props = db.find_matching_properties(req)

    loc = " / ".join(p for p in [req.get("city"), req.get("district")] if p) or ui_t(lang, "Farketmez", "Beliebig")
    sqm_s = format_sqm_range(req.get("min_sqm", 0), req.get("max_sqm", 0), req.get("sqm_mode", "net"), lang=lang)
    sqm_part = f" | 📐 {sqm_s}" if sqm_s else ""
    budget_s = format_price(req["max_price"], lang=lang) if req["max_price"] else ui_t(lang, "Sınırsız", "Unbegrenzt")
    msg = (
        ui_t(lang, "✅ <b>Müşteri Talebi Kaydedildi!</b>", "✅ <b>Kundengesuch gespeichert!</b>")
        + f"\n\n👤 {req['client_name']} ({req['phone'] or '-'})\n"
        f"🏷 {listing_label(req['listing_type'], lang=lang)} {req.get('property_type') or ui_t(lang, 'Farketmez', 'Beliebig')}\n"
        f"📍 {loc} | 🛏 {req['rooms'] or ui_t(lang, 'Farketmez', 'Beliebig')}{sqm_part}\n"
        f"💰 {ui_t(lang, 'Maks. Bütçe', 'Max. Budget')}: {budget_s}\n\n"
        + ui_t(
            lang,
            f"🏠 Şu an elimizde bu kritere uyan <b>{len(matching_props)} aktif portföy</b> var!",
            f"🏠 Aktuell gibt es <b>{len(matching_props)} passende aktive Objekte</b>!",
        )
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
    await update.message.reply_text(msg, reply_markup=_kb_for(uid, InlineKeyboardMarkup(buttons)), parse_mode=ParseMode.HTML)
    return ConversationHandler.END


# -------------------- PORTFÖY ARAMA --------------------

async def search_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    await query.edit_message_text(
        ui_t(
            lang,
            "🔍 <b>Portföy Arama</b>\n\nİlçe, oda sayısı, kod veya anahtar kelime yazın (örn: <code>Merkez</code>, <code>3+1</code>, <code>EML-1001</code>):",
            "🔍 <b>Objektsuche</b>\n\nBezirk, Zimmer, Code oder Suchbegriff eingeben (z.B. <code>Merkez</code>, <code>3+1</code>, <code>EML-1001</code>):",
        ),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return SEARCH_QUERY


async def search_execute(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    keyword = update.message.text.strip()
    props = db.list_properties(status=None, query=keyword, limit=15)
    if not props:
        await update.message.reply_text(
            ui_t(lang, f"❌ <b>{keyword}</b> için eşleşen portföy bulunamadı.", f"❌ Keine Objekte für <b>{keyword}</b> gefunden."),
            reply_markup=_main_menu_keyboard(uid),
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
        ui_t(lang, f"🔍 <b>'{keyword}'</b> için {len(props)} portföy bulundu:", f"🔍 {len(props)} Objekte für <b>'{keyword}'</b> gefunden:"),
        reply_markup=_kb_for(uid, InlineKeyboardMarkup(buttons)),
        parse_mode=ParseMode.HTML,
    )
    return ConversationHandler.END



async def adm_regions_txt_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if not query or not db.is_admin(query.from_user.id):
        return ConversationHandler.END
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    target_id = int(query.data.split(":")[2])
    context.user_data["assign_reg_uid"] = target_id
    cur = ", ".join(db.get_agent_regions(target_id)) or ui_t(lang, "Yok", "Keine")
    await query.edit_message_text(
        ui_t(
            lang,
            f"✍️ <b>Elle Bölge Ata</b>\n\nMevcut: <i>{cur}</i>\n"
            "Atamak istediğiniz mahalle veya ilçeleri virgülle ayırarak yazın (örn: <code>Fuatpaşa, Fatih, Tavşanlı</code>):",
            f"✍️ <b>Gebiete manuell eingeben</b>\n\nAktuell: <i>{cur}</i>\n"
            "Stadtteile oder Bezirke kommagetrennt eingeben (z.B. <code>Fuatpaşa, Fatih, Tavşanlı</code>):",
        ),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return ASSIGN_REGIONS_TEXT


async def adm_regions_txt_save(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    target_id = context.user_data.pop("assign_reg_uid", 0)
    if not target_id or not update.message:
        return ConversationHandler.END
    regs = [x.strip() for x in update.message.text.split(",") if x.strip()]
    db.set_agent_regions(target_id, regs)
    await update.message.reply_text(
        ui_t(
            lang,
            f"✅ Bölgeler kaydedildi: <b>{', '.join(regs) or 'Temizlendi'}</b>",
            f"✅ Gebiete gespeichert: <b>{', '.join(regs) or 'Geleert'}</b>",
        ),
        reply_markup=_kb_for(
            uid,
            InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Danışmana Dön", callback_data=f"adm:agent:{target_id}")]]),
        ),
        parse_mode=ParseMode.HTML,
    )
    return ConversationHandler.END


async def adm_auth_no_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if not query or not db.is_admin(query.from_user.id):
        return ConversationHandler.END
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    cur = settings.office_auth_no or ui_t(lang, "Tanımlı değil", "Nicht festgelegt")
    await query.edit_message_text(
        ui_t(
            lang,
            f"🪪 <b>Taşınmaz Ticareti Yetki Belge No</b>\n\nMevcut değer: <code>{cur}</code>\n"
            "Yeni belge numarasını yazın (kaldırmak için <code>temizle</code> yazın):",
            f"🪪 <b>Gewerbeerlaubnis-Nr.</b>\n\nAktueller Wert: <code>{cur}</code>\n"
            "Neue Nummer eingeben (zum Löschen <code>temizle</code> schreiben):",
        ),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return AUTH_NO_INPUT


async def adm_auth_no_save(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    if not db.is_admin(uid) or not update.message:
        return ConversationHandler.END
    lang = _lang_for(uid)
    raw = (update.message.text or "").strip()
    clean_val = "" if raw.lower() in ("temizle", "sil", "clear", "-") else raw[:40]
    settings.office_auth_no = clean_val
    update_env_var("OFFICE_AUTH_NO", clean_val)
    db.set_app_setting("office_auth_no", clean_val)
    await update.message.reply_text(
        ui_t(
            lang,
            f"✅ Taşınmaz Ticareti Yetki Belge No güncellendi: <b>{clean_val or 'Temizlendi'}</b>",
            f"✅ Gewerbeerlaubnis-Nr. aktualisiert: <b>{clean_val or 'Gelöscht'}</b>",
        ),
        reply_markup=_kb_for(
            uid,
            InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ İstatistikler & Ayarlar", callback_data="menu:stats")]]),
        ),
        parse_mode=ParseMode.HTML,
    )
    return ConversationHandler.END


async def adm_music_up_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if not query or not db.is_admin(query.from_user.id):
        return ConversationHandler.END
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    await query.edit_message_text(
        ui_t(
            lang,
            "🎵 <b>Reels Fon Müziği Yükle (Zero-Disk)</b>\n\n"
            "Şimdi bu sohbete bir <b>MP3 / Ses dosyası</b> gönderin.\n"
            "Dosya sunucuda tutulmaz, Telegram dosya kimliği ile Reels Stüdyosu kütüphanesine kaydedilir.\n"
            "<i>İsterseniz müzik kanalı içinde <code>/muzik_kanali</code> yazarak otomatik arşivlemeyi de kullanabilirsiniz.</i>",
            "🎵 <b>Reels-Musik hochladen (Zero-Disk)</b>\n\n"
            "Senden Sie jetzt eine <b>MP3- / Audiodatei</b> in diesen Chat.\n"
            "Die Datei wird nicht auf dem Server gespeichert, sondern per Telegram-File-ID registriert.",
        ),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return MUSIC_UPLOAD


async def adm_music_up_save(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    if not db.is_admin(uid) or not update.message:
        return ConversationHandler.END
    lang = _lang_for(uid)
    msg = update.message
    media_obj = msg.audio or msg.document
    if not media_obj:
        await msg.reply_text(
            ui_t(lang, "Lütfen geçerli bir MP3 veya ses dosyası gönderin.", "Bitte eine gültige Audio-/MP3-Datei senden.")
        )
        return MUSIC_UPLOAD
    mime = (getattr(media_obj, "mime_type", None) or "").lower()
    fname = (getattr(media_obj, "file_name", None) or "").lower()
    if not msg.audio and not (mime.startswith("audio/") or fname.endswith((".mp3", ".m4a", ".wav", ".ogg", ".aac"))):
        await msg.reply_text(
            ui_t(lang, "Lütfen ses formatında bir dosya (MP3/M4A/WAV/OGG) gönderin.", "Bitte eine Audiodatei (MP3/M4A/WAV/OGG) senden.")
        )
        return MUSIC_UPLOAD
    raw_title = (
        getattr(media_obj, "title", None)
        or getattr(media_obj, "file_name", None)
        or msg.caption
        or f"Fon Müziği #{msg.message_id}"
    )
    title = str(raw_title).strip()[:80]
    duration = int(getattr(media_obj, "duration", 0) or 0)
    has_default = db.get_default_music_track() is not None
    track = db.upsert_music_track(
        title=title,
        telegram_file_id=media_obj.file_id,
        channel_message_id=msg.message_id,
        duration=duration,
        is_default=(not has_default),
        added_by=uid,
    )
    if settings.music_channel_id:
        try:
            await context.bot.send_audio(
                chat_id=settings.music_channel_id,
                audio=media_obj.file_id,
                caption=f"🎵 {track['title']}",
            )
        except Exception:
            pass
    await msg.reply_text(
        ui_t(
            lang,
            f"✅ <b>{track['title']}</b> Reels müzik kütüphanesine eklendi! (Zero-Disk)",
            f"✅ <b>{track['title']}</b> zur Reels-Musikbibliothek hinzugefügt! (Zero-Disk)",
        ),
        reply_markup=_kb_for(
            uid,
            InlineKeyboardMarkup([[InlineKeyboardButton("🎵 Müzik Kütüphanesini Aç", callback_data="adm:music")]]),
        ),
        parse_mode=ParseMode.HTML,
    )
    return ConversationHandler.END


