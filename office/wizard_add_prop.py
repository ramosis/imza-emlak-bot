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
from services.i18n import localize_kb, ui_t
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
    cleanup_paths,
    download_media_to_temp,
    extract_message_media_entry,
    has_media_source,
)

logger = logging.getLogger(__name__)
from office.ui import (
    LAND_TYPES,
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
    SURVEY_LABEL_MAP,
    _build_room_queue,
    _cancel_kb,
    _is_authorized,
    _kb_for,
    _lang_for,
    _nav_kb,
    _property_actions_keyboard,
    _room_controls_keyboard,
    _survey_keyboard,
    _track_msg,
    _wiz_push,
    _wiz_reset,
)

# -------------------- PORTFÖY EKLEME (ANKET + ODA BAZLI ÇEKİM) --------------------

async def add_prop_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query:
        await query.answer()
        user_id = query.from_user.id
    else:
        user_id = update.effective_user.id if update.effective_user else 0

    if not _is_authorized(user_id):
        return ConversationHandler.END

    lang = _lang_for(user_id)
    context.user_data["new_prop"] = {"city": settings.office_city, "created_by": user_id}
    context.user_data["survey_keys"] = []
    context.user_data["new_prop_media"] = []
    context.user_data["room_queue"] = []
    context.user_data["room_idx"] = 0

    _wiz_reset(context)
    kb = _kb_for(
        user_id,
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🏷 Satılık", callback_data="lt:satilik"),
                    InlineKeyboardButton("🔑 Kiralık", callback_data="lt:kiralik"),
                ],
                [
                    InlineKeyboardButton("🏪 Devren Satılık", callback_data="lt:devren_satilik"),
                    InlineKeyboardButton("🏪 Devren Kiralık", callback_data="lt:devren_kiralik"),
                ],
                [InlineKeyboardButton("🏗 Kat Karşılığı", callback_data="lt:kat_karsiligi")],
                [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
            ]
        ),
    )
    msg = ui_t(
        lang,
        "➕ <b>Yeni Portföy & Saha Anketi</b>\n\n1/11 — İlan türünü seçin:",
        "➕ <b>Neues Objekt & Vor-Ort-Umfrage</b>\n\n1/11 — Inseratsart wählen:",
    )
    _wiz_push(context, P_LISTING_TYPE, msg, kb, ParseMode.HTML)
    if query:
        await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    elif update.message:
        await update.message.reply_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return P_LISTING_TYPE


async def add_prop_listing_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    lang = _lang_for(query.from_user.id)
    context.user_data["new_prop"]["listing_type"] = query.data.split(":")[1]

    kb = _nav_kb(
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🏢 Daire", callback_data="pt:Daire"),
                    InlineKeyboardButton("🏡 Villa", callback_data="pt:Villa"),
                ],
                [
                    InlineKeyboardButton("🏠 Müstakil Ev", callback_data="pt:Müstakil Ev"),
                    InlineKeyboardButton("🏬 Dükkan & Mağaza", callback_data="pt:Dükkan & Mağaza"),
                ],
                [
                    InlineKeyboardButton("🏪 İş Yeri", callback_data="pt:İş Yeri"),
                    InlineKeyboardButton("🏗 Arsa", callback_data="pt:Arsa"),
                ],
                [
                    InlineKeyboardButton("🌾 Tarla", callback_data="pt:Tarla"),
                    InlineKeyboardButton("🌳 Bağ & Bahçe", callback_data="pt:Bağ & Bahçe"),
                ],
            ]
        ),
        lang=lang,
    )
    msg = ui_t(lang, "2/11 — Mülk tipini seçin:", "2/11 — Objektart wählen:")
    _wiz_push(context, P_PROP_TYPE, msg, kb, ParseMode.HTML)
    await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return P_PROP_TYPE


def _city_keyboard(lang: str = "tr") -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = [
        [InlineKeyboardButton("⚡ Hızlı: Kütahya / Merkez", callback_data="city:quick_km")],
        [
            InlineKeyboardButton("📍 Kütahya (Standart)", callback_data="city:idx:0"),
            InlineKeyboardButton("Eskişehir", callback_data="city:idx:1"),
        ],
        [
            InlineKeyboardButton("Bursa", callback_data="city:idx:2"),
            InlineKeyboardButton("Afyonkarahisar", callback_data="city:idx:3"),
        ],
        [InlineKeyboardButton("✍️ Başka İl (Elle Yaz)", callback_data="city:manual")],
        [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
    ]
    return localize_kb(InlineKeyboardMarkup(rows), lang)


def _district_keyboard(city: str, lang: str = "tr") -> InlineKeyboardMarkup:
    districts = DISTRICTS_BY_CITY.get(city, [])
    rows: List[List[InlineKeyboardButton]] = []
    pair: List[InlineKeyboardButton] = []
    for idx, dist in enumerate(districts):
        if city == DEFAULT_CITY and dist == DEFAULT_DISTRICT:
            label = ui_t(lang, f"📍 {dist} (Standart)", f"📍 {dist} (Standard)")
        else:
            label = dist
        pair.append(InlineKeyboardButton(label, callback_data=f"dist:idx:{idx}"))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([InlineKeyboardButton("✍️ Başka İlçe (Elle Yaz)", callback_data="dist:manual")])
    rows.append([InlineKeyboardButton("❌ İptal", callback_data="cancel")])
    return localize_kb(InlineKeyboardMarkup(rows), lang)


def _neighborhood_keyboard(page: int = 0, per_page: int = 16, lang: str = "tr") -> InlineKeyboardMarkup:
    total = len(KUTAHYA_MERKEZ_NEIGHBORHOODS)
    start = page * per_page
    end = min(start + per_page, total)
    rows: List[List[InlineKeyboardButton]] = []
    pair: List[InlineKeyboardButton] = []
    for idx in range(start, end):
        pair.append(
            InlineKeyboardButton(
                KUTAHYA_MERKEZ_NEIGHBORHOODS[idx], callback_data=f"nb:idx:{idx}"
            )
        )
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)

    nav: List[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Önceki", callback_data=f"nb:page:{page - 1}"))
    if end < total:
        nav.append(InlineKeyboardButton("Sonraki ➡️", callback_data=f"nb:page:{page + 1}"))
    if nav:
        rows.append(nav)

    rows.append(
        [
            InlineKeyboardButton("✍️ Elle Yaz", callback_data="nb:manual"),
            InlineKeyboardButton("⏭ Geç", callback_data="nb:skip"),
        ]
    )
    rows.append([InlineKeyboardButton("❌ İptal Et", callback_data="cancel")])
    return localize_kb(InlineKeyboardMarkup(rows), lang)


def _rooms_keyboard(lang: str = "tr") -> InlineKeyboardMarkup:
    return localize_kb(
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("1+1", callback_data="rm:1+1"),
                    InlineKeyboardButton("2+1", callback_data="rm:2+1"),
                    InlineKeyboardButton("3+1", callback_data="rm:3+1"),
                ],
                [
                    InlineKeyboardButton("4+1", callback_data="rm:4+1"),
                    InlineKeyboardButton("5+1", callback_data="rm:5+1"),
                    InlineKeyboardButton("Yok / Arsa", callback_data="rm:-"),
                ],
                [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
            ]
        ),
        lang,
    )


async def add_prop_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    lang = _lang_for(query.from_user.id)
    context.user_data["new_prop"]["property_type"] = query.data.split(":")[1]
    kb = _nav_kb(_city_keyboard(lang), lang=lang)
    msg = ui_t(lang, "3/12 — <b>İl</b> seçin (veya doğrudan yazın):", "3/12 — <b>Stadt / Provinz</b> wählen (oder eingeben):")
    await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    _wiz_push(context, P_CITY, msg, kb, ParseMode.HTML)
    return P_CITY


async def add_prop_city_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    data = query.data

    if data == "city:quick_km":
        context.user_data["new_prop"]["city"] = DEFAULT_CITY
        context.user_data["new_prop"]["district"] = DEFAULT_DISTRICT
        await query.edit_message_text(
            ui_t(
                lang,
                "5/12 — <b>Kütahya / Merkez Mahalle</b> seçin (veya doğrudan yazın):",
                "5/12 — <b>Kütahya / Merkez Stadtteil</b> wählen (oder eingeben):",
            ),
            reply_markup=_neighborhood_keyboard(page=0, lang=lang),
            parse_mode=ParseMode.HTML,
        )
        return P_NEIGHBORHOOD

    if data == "city:manual":
        await query.edit_message_text(
            ui_t(lang, "3/12 — <b>İl</b> adını elle yazın:", "3/12 — <b>Stadt / Provinz</b> manuell eingeben:"),
            reply_markup=_cancel_kb(uid),
            parse_mode=ParseMode.HTML,
        )
        return P_CITY

    idx = int(data.split(":")[2])
    city = CITIES[idx] if 0 <= idx < len(CITIES) else DEFAULT_CITY
    context.user_data["new_prop"]["city"] = city
    await query.edit_message_text(
        ui_t(
            lang,
            f"4/12 — <b>{city}</b> için <b>İlçe</b> seçin (veya doğrudan yazın):",
            f"4/12 — <b>Bezirk</b> für <b>{city}</b> wählen (oder eingeben):",
        ),
        reply_markup=_district_keyboard(city, lang=lang),
        parse_mode=ParseMode.HTML,
    )
    return P_DISTRICT


async def add_prop_city_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    city = update.message.text.strip()
    context.user_data["new_prop"]["city"] = city
    if city in DISTRICTS_BY_CITY:
        await update.message.reply_text(
            ui_t(
                lang,
                f"4/12 — <b>{city}</b> için <b>İlçe</b> seçin (veya doğrudan yazın):",
                f"4/12 — <b>Bezirk</b> für <b>{city}</b> wählen (oder eingeben):",
            ),
            reply_markup=_district_keyboard(city, lang=lang),
            parse_mode=ParseMode.HTML,
        )
    else:
        await update.message.reply_text(
            ui_t(lang, f"4/12 — <b>{city}</b> için <b>İlçe</b> adını yazın:", f"4/12 — <b>Bezirk</b> für <b>{city}</b> eingeben:"),
            reply_markup=_cancel_kb(uid),
            parse_mode=ParseMode.HTML,
        )
    return P_DISTRICT


async def add_prop_district_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    data = query.data
    city = context.user_data["new_prop"].get("city", DEFAULT_CITY)

    if data == "dist:manual":
        await query.edit_message_text(
            ui_t(lang, f"4/12 — <b>{city}</b> için <b>İlçe</b> adını elle yazın:", f"4/12 — <b>Bezirk</b> für <b>{city}</b> manuell eingeben:"),
            reply_markup=_cancel_kb(uid),
            parse_mode=ParseMode.HTML,
        )
        return P_DISTRICT

    idx = int(data.split(":")[2])
    districts = DISTRICTS_BY_CITY.get(city, [])
    district = districts[idx] if 0 <= idx < len(districts) else DEFAULT_DISTRICT
    context.user_data["new_prop"]["district"] = district

    if city == DEFAULT_CITY and district == DEFAULT_DISTRICT:
        await query.edit_message_text(
            ui_t(lang, "5/12 — <b>Kütahya / Merkez Mahalle</b> seçin (veya doğrudan yazın):", "5/12 — <b>Kütahya / Merkez Stadtteil</b> wählen (oder eingeben):"),
            reply_markup=_neighborhood_keyboard(page=0, lang=lang),
            parse_mode=ParseMode.HTML,
        )
    else:
        kb = _kb_for(
            uid,
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("⏭ Geç", callback_data="nb:skip")],
                    [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
                ]
            ),
        )
        await query.edit_message_text(
            ui_t(lang, f"5/12 — <b>{city} / {district}</b> için <b>Mahalle / Semt</b> yazın:", f"5/12 — <b>Stadtteil</b> für <b>{city} / {district}</b> eingeben:"),
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
    return P_NEIGHBORHOOD


async def add_prop_district_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    district = update.message.text.strip()
    city = context.user_data["new_prop"].get("city", DEFAULT_CITY)
    context.user_data["new_prop"]["district"] = district

    if city == DEFAULT_CITY and district.lower() == DEFAULT_DISTRICT.lower():
        context.user_data["new_prop"]["district"] = DEFAULT_DISTRICT
        await update.message.reply_text(
            ui_t(lang, "5/12 — <b>Kütahya / Merkez Mahalle</b> seçin (veya doğrudan yazın):", "5/12 — <b>Kütahya / Merkez Stadtteil</b> wählen (oder eingeben):"),
            reply_markup=_neighborhood_keyboard(page=0, lang=lang),
            parse_mode=ParseMode.HTML,
        )
    else:
        kb = _kb_for(
            uid,
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("⏭ Geç", callback_data="nb:skip")],
                    [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
                ]
            ),
        )
        await update.message.reply_text(
            ui_t(lang, f"5/12 — <b>{city} / {district}</b> için <b>Mahalle / Semt</b> yazın:", f"5/12 — <b>Stadtteil</b> für <b>{city} / {district}</b> eingeben:"),
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
    return P_NEIGHBORHOOD


async def add_prop_neighborhood_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    data = query.data

    if data.startswith("nb:page:"):
        page = int(data.split(":")[2])
        await query.edit_message_reply_markup(reply_markup=_neighborhood_keyboard(page=page, lang=lang))
        return P_NEIGHBORHOOD

    if data == "nb:manual":
        await query.edit_message_text(
            ui_t(lang, "5/12 — <b>Mahalle / Semt</b> adını elle yazın (geçmek için <code>-</code>):", "5/12 — <b>Stadtteil</b> manuell eingeben (<code>-</code> zum Überspringen):"),
            reply_markup=_cancel_kb(uid),
            parse_mode=ParseMode.HTML,
        )
        return P_NEIGHBORHOOD

    if data == "nb:skip":
        context.user_data["new_prop"]["neighborhood"] = ""
    else:
        idx = int(data.split(":")[2])
        nb = KUTAHYA_MERKEZ_NEIGHBORHOODS[idx] if 0 <= idx < len(KUTAHYA_MERKEZ_NEIGHBORHOODS) else ""
        context.user_data["new_prop"]["neighborhood"] = nb

    if context.user_data["new_prop"].get("property_type") in LAND_TYPES:
        context.user_data["new_prop"]["rooms"] = ""
        context.user_data["new_prop"]["floor"] = ""
        await query.edit_message_text(
            ui_t(lang, "6/12 — <b>Arsa / Tarla Alanı (m²)</b> yazın (örn: 500, 3500):", "6/12 — <b>Grundstücksfläche (m²)</b> eingeben (z.B. 500, 3500):"),
            reply_markup=_cancel_kb(uid),
            parse_mode=ParseMode.HTML,
        )
        return P_AREA

    await query.edit_message_text(
        ui_t(lang, "6/12 — <b>Oda sayısını</b> seçin (veya elle yazın, örn: 3+2):", "6/12 — <b>Zimmeranzahl</b> wählen (oder eingeben, z.B. 3+2):"),
        reply_markup=_rooms_keyboard(lang=lang),
        parse_mode=ParseMode.HTML,
    )
    return P_ROOMS


async def add_prop_neighborhood_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    val = update.message.text.strip()
    context.user_data["new_prop"]["neighborhood"] = "" if val == "-" else val
    if context.user_data["new_prop"].get("property_type") in LAND_TYPES:
        context.user_data["new_prop"]["rooms"] = ""
        context.user_data["new_prop"]["floor"] = ""
        await update.message.reply_text(
            ui_t(lang, "6/12 — <b>Arsa / Tarla Alanı (m²)</b> yazın (örn: 500, 3500):", "6/12 — <b>Grundstücksfläche (m²)</b> eingeben (z.B. 500, 3500):"),
            reply_markup=_cancel_kb(uid),
            parse_mode=ParseMode.HTML,
        )
        return P_AREA

    await update.message.reply_text(
        ui_t(lang, "6/12 — <b>Oda sayısını</b> seçin (veya elle yazın, örn: 3+2):", "6/12 — <b>Zimmeranzahl</b> wählen (oder eingeben, z.B. 3+2):"),
        reply_markup=_rooms_keyboard(lang=lang),
        parse_mode=ParseMode.HTML,
    )
    return P_ROOMS


async def add_prop_rooms_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    val = query.data.split(":")[1]
    context.user_data["new_prop"]["rooms"] = "" if val == "-" else val
    await query.edit_message_text(
        ui_t(lang, "6/11 — <b>Brüt / Net Metrekare (m²)</b> yazın (örn: <code>145/120</code> veya sadece <code>145</code>):", "6/11 — <b>Brutto / Netto m²</b> eingeben (z.B. <code>145/120</code> oder <code>145</code>):"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return P_AREA


async def add_prop_rooms_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    val = update.message.text.strip()
    context.user_data["new_prop"]["rooms"] = "" if val == "-" else val
    await update.message.reply_text(
        ui_t(lang, "6/11 — <b>Brüt / Net Metrekare (m²)</b> yazın (örn: <code>145/120</code> veya sadece <code>145</code>):", "6/11 — <b>Brutto / Netto m²</b> eingeben (z.B. <code>145/120</code> oder <code>145</code>):"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return P_AREA


async def add_prop_area(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    import re as _re
    nums = [int(n) for n in _re.findall(r"\d+", update.message.text or "")]
    if len(nums) >= 2:
        gross_m2, net_m2 = nums[0], nums[1]
        context.user_data["new_prop"]["gross_sqm"] = gross_m2
        context.user_data["new_prop"]["net_sqm"] = net_m2
        context.user_data["new_prop"]["area_sqm"] = net_m2 or gross_m2
    elif len(nums) == 1:
        context.user_data["new_prop"]["gross_sqm"] = nums[0]
        context.user_data["new_prop"]["net_sqm"] = 0
        context.user_data["new_prop"]["area_sqm"] = nums[0]
    else:
        context.user_data["new_prop"]["gross_sqm"] = 0
        context.user_data["new_prop"]["net_sqm"] = 0
        context.user_data["new_prop"]["area_sqm"] = 0
    if context.user_data["new_prop"].get("property_type") in LAND_TYPES:
        await update.message.reply_text(
            ui_t(lang, "8/12 — <b>Fiyat (TL)</b> yazın (örn: 2500000 veya 2.5m):", "8/12 — <b>Preis (TL)</b> eingeben (z.B. 2500000 oder 2.5m):"),
            reply_markup=_cancel_kb(uid),
            parse_mode=ParseMode.HTML,
        )
        return P_PRICE
    await update.message.reply_text(
        ui_t(lang, "7/12 — <b>Kat bilgisi</b> yazın (örn: 4. Kat, Bahçe Katı; geçmek için <code>-</code>):", "7/12 — <b>Etage</b> eingeben (z.B. 4. OG, EG; <code>-</code> zum Überspringen):"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return P_FLOOR


async def add_prop_floor(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    val = update.message.text.strip()
    context.user_data["new_prop"]["floor"] = "" if val == "-" else val
    await update.message.reply_text(
        ui_t(lang, "8/11 — <b>Fiyat (TL)</b> yazın (örn: 8500000 veya 8.5m veya 45bin):", "8/11 — <b>Preis (TL)</b> eingeben (z.B. 8500000 oder 8.5m):"),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return P_PRICE


async def add_prop_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    price = parse_price(update.message.text)
    if price <= 0:
        await update.message.reply_text(
            ui_t(lang, "⚠️ Geçerli bir fiyat yazın (örn: 8500000 veya 8.5m):", "⚠️ Bitte einen gültigen Preis eingeben (z.B. 8500000 oder 8.5m):"),
            reply_markup=_cancel_kb(uid),
        )
        return P_PRICE
    context.user_data["new_prop"]["price"] = price

    selected = context.user_data.get("survey_keys", [])
    prop_type = context.user_data["new_prop"].get("property_type", "Daire")
    if prop_type in LAND_TYPES:
        prompt_text = ui_t(
            lang,
            f"9/12 — <b>{prop_type} Özellik & İmar Anketi</b>\n\nTapu, imar, cephe ve altyapı özelliklerini işaretleyin:",
            f"9/12 — <b>{prop_type} Ausstattung & Baurecht-Umfrage</b>\n\nMarkieren Sie Grundbuch-, Bau- und Infrastrukturmerkmale:",
        )
    else:
        prompt_text = ui_t(
            lang,
            "9/12 — <b>Daire Özellik & Bölüm Anketi</b>\n\n"
            "Mülkte bulunan bölümleri ve özellikleri işaretleyin.\n"
            "<i>(Kiler, Alaturka WC, Ebeveyn Banyosu, Balkon gibi seçimleriniz birazdan oda fotoğraf çekim listesini otomatik oluşturacak!)</i>",
            "9/12 — <b>Objekt- & Raum-Umfrage</b>\n\n"
            "Markieren Sie vorhandene Räume und Merkmale.\n"
            "<i>(Ihre Auswahl erstellt automatisch die Checkliste für die Raumfotos!)</i>",
        )
    await update.message.reply_text(
        prompt_text,
        reply_markup=_survey_keyboard(selected, prop_type=prop_type, lang=lang),
        parse_mode=ParseMode.HTML,
    )
    return P_SURVEY


async def add_prop_survey_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    lang = _lang_for(query.from_user.id)
    key = query.data.split(":")[2]
    selected: List[str] = context.user_data.setdefault("survey_keys", [])
    if key in selected:
        selected.remove(key)
    else:
        selected.append(key)
    prop_type = context.user_data.get("new_prop", {}).get("property_type", "Daire")
    await query.edit_message_reply_markup(reply_markup=_survey_keyboard(selected, prop_type=prop_type, lang=lang))
    return P_SURVEY


async def add_prop_survey_done(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    selected: List[str] = context.user_data.get("survey_keys", [])
    labels = [SURVEY_LABEL_MAP[k] for k in selected if k in SURVEY_LABEL_MAP]
    context.user_data["new_prop"]["features"] = ", ".join(labels)

    p = context.user_data["new_prop"]
    auto_parts = [p.get("district", ""), p.get("neighborhood", ""), p.get("rooms", ""), p.get("property_type", "")]
    auto_title = " ".join(x for x in auto_parts if x).strip() or "Yeni Portföy"
    context.user_data["auto_title"] = auto_title

    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(f"✨ Otomatik Kullan: {auto_title}", callback_data="title:auto")],
                [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
            ]
        ),
    )
    await query.edit_message_text(
        ui_t(
            lang,
            "10/11 — <b>İlan başlığını</b> yazın veya aşağıdaki otomatik başlığı seçin:",
            "10/11 — <b>Inseratstitel</b> eingeben oder unten automatischen Titel wählen:",
        ),
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return P_TITLE


def _owner_prompt_text(new_prop: Dict[str, Any], lang: str = "tr") -> str:
    base = ui_t(
        lang,
        "11/11 — <b>Mal sahibi bilgisi ve gizli ofis notu</b> (müşterilerle ASLA paylaşılmaz)\n"
        "(örn: Mehmet Bey 0532..., anahtar ofiste; geçmek için <code>-</code>):",
        "11/11 — <b>Eigentümerdaten & interne Büronotiz</b> (wird NIE mit Kunden geteilt)\n"
        "(z.B. Name 0532..., Schlüssel im Büro; <code>-</code> zum Überspringen):",
    )
    owner_name = new_prop.get("owner_name", "")
    owner_phone = new_prop.get("owner_phone", "")
    if owner_name or owner_phone:
        prefill = " - ".join(x for x in [owner_name, owner_phone] if x)
        return ui_t(
            lang,
            f"11/11 — <b>Mal sahibi bilgisi ve gizli ofis notu</b> (müşterilerle ASLA paylaşılmaz)\n"
            f"<i>Kayıttan aktarılan: <b>{prefill}</b></i>\n"
            "Ek not yazabilir veya mevcut bilgiyi korumak için <code>-</code> gönderebilirsiniz:",
            f"11/11 — <b>Eigentümerdaten & interne Büronotiz</b> (wird NIE mit Kunden geteilt)\n"
            f"<i>Übernommen: <b>{prefill}</b></i>\n"
            "Zusatznotiz eingeben oder <code>-</code> zum Beibehalten senden:",
        )
    return base


async def add_prop_title_auto(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    context.user_data["new_prop"]["title"] = context.user_data.get("auto_title", "Yeni Portföy")
    await query.edit_message_text(
        _owner_prompt_text(context.user_data["new_prop"], lang=lang),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return P_OWNER


async def add_prop_title_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    context.user_data["new_prop"]["title"] = update.message.text.strip()
    await update.message.reply_text(
        _owner_prompt_text(context.user_data["new_prop"], lang=lang),
        reply_markup=_cancel_kb(uid),
        parse_mode=ParseMode.HTML,
    )
    return P_OWNER


async def _send_room_prompt(target_msg, context: ContextTypes.DEFAULT_TYPE, uid: int = 0) -> None:
    lang = _lang_for(uid)
    queue: List[str] = context.user_data["room_queue"]
    idx: int = context.user_data["room_idx"]
    saved_count = len([m for m in context.user_data.get("new_prop_media", []) if not m.get("deleted")])
    room_name = queue[idx]
    text = ui_t(
        lang,
        f"📸 <b>ODA ÇEKİMİ ({idx + 1}/{len(queue)}): {room_name.upper()}</b>\n\n"
        f"Şimdi <b>{room_name}</b> fotoğraf(lar)ını çekip gönderin (isterseniz video da atabilirsiniz).\n"
        "Beğenmediğiniz kareyi fotoğrafın altındaki <b>🗑 Ele</b> butonuyla anında silebilirsiniz.",
        f"📸 <b>RAUM-AUFNAHME ({idx + 1}/{len(queue)}): {room_name.upper()}</b>\n\n"
        f"Senden Sie jetzt Fotos (oder Videos) für <b>{room_name}</b>.\n"
        "Nicht benötigte Aufnahmen können Sie sofort mit <b>🗑 Verwerfen</b> entfernen.",
    )
    await target_msg.reply_text(
        text,
        reply_markup=_room_controls_keyboard(idx, len(queue), saved_count, lang=lang),
        parse_mode=ParseMode.HTML,
    )


async def add_prop_owner(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    val = update.message.text.strip()
    if val != "-":
        context.user_data["new_prop"]["owner_notes"] = val

    prop = context.user_data["new_prop"]
    survey_keys = context.user_data.get("survey_keys", [])
    queue = _build_room_queue(prop.get("property_type", "Daire"), prop.get("rooms", ""), survey_keys)
    context.user_data["room_queue"] = queue
    context.user_data["room_idx"] = 0
    context.user_data["upload_mode"] = "batch"

    kb = _kb_for(
        uid,
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📸 Oda Oda Çek (Saha Modu)", callback_data="mode:room")],
                [InlineKeyboardButton("📂 Toplu / Manuel Yükle (Galeri)", callback_data="mode:batch")],
                [InlineKeyboardButton("⏭ Şimdilik Medyasız Kaydet", callback_data="media:done")],
                [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
            ]
        ),
    )
    await update.message.reply_text(
        ui_t(
            lang,
            "📸 <b>Fotoğraf / Video Yükleme Şeklini Seçin:</b>\n\n"
            "• <b>Oda Oda Çek:</b> Anketinize göre sırayla her odayı ister.\n"
            "• <b>Toplu / Manuel Yükle:</b> Mal sahibinden veya başka ofisten gelen tüm fotoğraf/videoları tek seferde atarsınız (sonradan oda etiketi ekleyebilir veya silebilirsiniz).",
            "📸 <b>Upload-Modus wählen:</b>\n\n"
            "• <b>Raum für Raum:</b> Fragt anhand Ihrer Umfrage Raum für Raum ab.\n"
            "• <b>Sammel-Upload:</b> Alle Fotos/Videos auf einmal senden (Raum-Labels lassen sich danach ergänzen).",
        ),
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return P_MEDIA


async def add_prop_choose_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    mode = query.data.split(":")[1]
    context.user_data["upload_mode"] = mode

    if mode == "room":
        queue = context.user_data.get("room_queue", ["Genel"])
        await query.edit_message_text(
            ui_t(
                lang,
                f"📋 Anketinize göre çekim listesi hazırlandı ({len(queue)} bölüm):\n",
                f"📋 Checkliste erstellt ({len(queue)} Bereiche):\n",
            )
            + " → ".join(queue)
        )
        await _send_room_prompt(query.message, context, uid=uid)
    else:
        kb = _kb_for(
            uid,
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("✅ Yüklemeyi Bitir ve Kaydet", callback_data="media:done")],
                    [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
                ]
            ),
        )
        await query.edit_message_text(
            ui_t(
                lang,
                "📂 <b>Toplu / Manuel Yükleme Modu</b>\n\n"
                "Galerinizden veya mal sahibinden gelen tüm fotoğraf/videoları şimdi peş peşe gönderin.\n"
                "İsterseniz gelen her karenin altından <b>⭐ Kapak Yap</b> veya <b>🗑 Ele</b> diyebilirsiniz. Bitince alttaki butona basın:",
                "📂 <b>Sammel-Upload-Modus</b>\n\n"
                "Senden Sie jetzt nacheinander alle Fotos/Videos aus der Galerie.\n"
                "Danach können Sie <b>⭐ Als Titelbild</b> wählen oder verwerfen. Klicken Sie am Ende auf Speichern:",
            ),
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
    return P_MEDIA


async def add_prop_receive_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    media_list: List[Dict[str, Any]] = context.user_data.setdefault("new_prop_media", [])
    upload_mode = context.user_data.get("upload_mode", "batch")
    queue: List[str] = context.user_data.get("room_queue", ["Genel"])
    idx: int = context.user_data.get("room_idx", 0)
    room_name = queue[idx] if (upload_mode == "room" and idx < len(queue)) else "Genel"

    try:
        entry = await extract_message_media_entry(context.bot, update.message, MEDIA_DIR / "_staging")
    except ValueError:
        await update.message.reply_text(
            ui_t(
                lang,
                "⚠️ Bu dosya geçerli bir fotoğraf veya video değil. Lütfen fotoğraf/video gönderin.",
                "⚠️ Keine gültige Bild-/Videodatei. Bitte Foto oder Video senden.",
            )
        )
        return P_MEDIA
    if not entry:
        return P_MEDIA

    item_idx = len(media_list)
    media_list.append(
        {
            "type": entry["type"],
            "file_id": entry.get("file_id", ""),
            "file_path": entry.get("file_path", ""),
            "room": room_name,
            "is_cover": False,
            "deleted": False,
        }
    )

    active_count = len([m for m in media_list if not m["deleted"]])
    rows = [
        [
            InlineKeyboardButton("⭐ Kapak Yap", callback_data=f"shot:cover:{item_idx}"),
            InlineKeyboardButton("🗑 Bu Kareyi Ele", callback_data=f"shot:del:{item_idx}"),
        ]
    ]
    if upload_mode == "room" and idx + 1 < len(queue):
        rows.append([InlineKeyboardButton("➡️ Sonraki Oda", callback_data="room:next")])
    rows.append([InlineKeyboardButton(f"✅ Bitir ve Kaydet ({active_count})", callback_data="media:done")])

    sent_shot = await update.message.reply_text(
        ui_t(
            lang,
            f"✅ <b>{room_name}</b> medyası eklendi (#{active_count}).",
            f"✅ Medium für <b>{room_name}</b> hinzugefügt (#{active_count}).",
        ),
        reply_to_message_id=update.message.message_id,
        reply_markup=_kb_for(uid, InlineKeyboardMarkup(rows)),
        parse_mode=ParseMode.HTML,
    )
    _track_msg(context, sent_shot.message_id)
    return P_MEDIA


async def add_prop_shot_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    uid = query.from_user.id
    lang = _lang_for(uid)
    _, action, idx_str = query.data.split(":")
    item_idx = int(idx_str)
    media_list: List[Dict[str, Any]] = context.user_data.get("new_prop_media", [])
    upload_mode = context.user_data.get("upload_mode", "batch")
    queue: List[str] = context.user_data.get("room_queue", ["Genel"])
    idx: int = context.user_data.get("room_idx", 0)

    if item_idx >= len(media_list):
        await query.answer(ui_t(lang, "Kare bulunamadı.", "Aufnahme nicht gefunden."))
        return P_MEDIA

    if action == "del":
        media_list[item_idx]["deleted"] = True
        media_list[item_idx]["is_cover"] = False
        staged_fp = (media_list[item_idx].get("file_path") or "").strip()
        if staged_fp:
            cleanup_paths(Path(staged_fp))
            media_list[item_idx]["file_path"] = ""
        active_count = len([m for m in media_list if not m["deleted"]])
        del_rows = []
        if upload_mode == "room" and idx + 1 < len(queue):
            del_rows.append([InlineKeyboardButton("➡️ Sonraki Oda", callback_data="room:next")])
        del_rows.append([InlineKeyboardButton(f"✅ Bitir ve Kaydet ({active_count})", callback_data="media:done")])
        await query.answer(ui_t(lang, "Kare elendi!", "Verworfen!"))
        await query.edit_message_text(
            ui_t(
                lang,
                f"🗑 <s>{media_list[item_idx]['room']} karesi elendi</s>",
                f"🗑 <s>Aufnahme ({media_list[item_idx]['room']}) verworfen</s>",
            ),
            reply_markup=_kb_for(uid, InlineKeyboardMarkup(del_rows)),
            parse_mode=ParseMode.HTML,
        )
    elif action == "cover":
        for m in media_list:
            m["is_cover"] = False
        media_list[item_idx]["is_cover"] = True
        media_list[item_idx]["deleted"] = False
        active_count = len([m for m in media_list if not m["deleted"]])
        cov_rows = []
        if upload_mode == "room" and idx + 1 < len(queue):
            cov_rows.append([InlineKeyboardButton("➡️ Sonraki Oda", callback_data="room:next")])
        cov_rows.append([InlineKeyboardButton(f"✅ Bitir ve Kaydet ({active_count})", callback_data="media:done")])
        await query.answer(ui_t(lang, "Kapak fotoğrafı olarak seçildi!", "Als Titelbild gewählt!"))
        await query.edit_message_text(
            ui_t(
                lang,
                f"⭐ <b>{media_list[item_idx]['room']}</b> karesi <b>Kapak Fotoğrafı</b> seçildi!",
                f"⭐ Aufnahme (<b>{media_list[item_idx]['room']}</b>) als <b>Titelbild</b> gewählt!",
            ),
            reply_markup=_kb_for(uid, InlineKeyboardMarkup(cov_rows)),
            parse_mode=ParseMode.HTML,
        )
    return P_MEDIA


async def add_prop_room_nav(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    lang = _lang_for(uid)
    queue: List[str] = context.user_data.get("room_queue", [])
    idx: int = context.user_data.get("room_idx", 0)

    if idx + 1 < len(queue):
        context.user_data["room_idx"] = idx + 1
        await _send_room_prompt(query.message, context, uid=uid)
    else:
        saved_count = len([m for m in context.user_data.get("new_prop_media", []) if not m.get("deleted")])
        await query.message.reply_text(
            ui_t(
                lang,
                "🎉 Tüm odalar tamamlandı! Kaydetmek için aşağıdaki butona basın:",
                "🎉 Alle Räume fertig! Zum Speichern unten tippen:",
            ),
            reply_markup=_kb_for(
                uid,
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton(f"✅ Kaydet ({saved_count} medya)", callback_data="media:done")]]
                ),
            ),
        )
    return P_MEDIA


async def add_prop_finish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    uid = query.from_user.id
    lang = _lang_for(uid)
    await query.answer(ui_t(lang, "Portföy kaydediliyor...", "Objekt wird gespeichert..."))

    prop_data = context.user_data.get("new_prop", {})
    raw_media: List[Dict[str, Any]] = context.user_data.get("new_prop_media", [])
    kept_media = [m for m in raw_media if not m.get("deleted")]

    if not any(m.get("is_cover") for m in kept_media):
        first_photo = next((m for m in kept_media if m["type"] == "photo"), None)
        if first_photo:
            first_photo["is_cover"] = True

    prop = db.add_property(prop_data)

    archived_raw_count = 0
    for item in kept_media:
        staged_fp = (item.get("file_path") or "").strip()
        final_fp_str = ""
        if staged_fp and Path(staged_fp).exists():
            src_p = Path(staged_fp)
            prop_dir = MEDIA_DIR / prop["code"]
            prop_dir.mkdir(parents=True, exist_ok=True)
            dest_p = prop_dir / src_p.name
            try:
                shutil.move(str(src_p), str(dest_p))
                final_fp_str = str(dest_p)
            except OSError:
                final_fp_str = staged_fp

        mid = db.add_media(
            prop["id"],
            item["type"],
            file_path=final_fp_str,
            telegram_file_id=item.get("file_id", ""),
            room_label=item.get("room", ""),
            is_cover=1 if item.get("is_cover") else 0,
        )
        if await archive_and_cleanup_staged_media(
            context.bot,
            db,
            prop,
            mid,
            item["type"],
            file_path_str=final_fp_str,
            telegram_file_id=item.get("file_id", ""),
            room_label=item.get("room", ""),
        ):
            archived_raw_count += 1

    has_photos = any(m["type"] == "photo" for m in kept_media)
    if not has_photos and prop.get("status", "aktif") not in ("pasif", "satildi"):
        owner_uid = int(prop.get("created_by") or uid)
        db.ensure_photo_task(prop["id"], prop["code"], prop["title"], owner_uid)

    matches = db.find_matching_requests(prop)
    notified_customers = await notify_matching_customers(prop, matches)

    summary = (
        f"{ui_t(lang, '✅ <b>Portföy Kaydedildi!</b>', '✅ <b>Objekt gespeichert!</b>')}\n\n"
        f"{format_property_card(prop, include_owner=True, lang=lang)}\n\n"
        + ui_t(
            lang,
            f"📸 Kaydedilen medya: <b>{len(kept_media)}</b> (Elenen: {len(raw_media) - len(kept_media)})\n"
            f"🎯 Eşleşen müşteri talebi: <b>{len(matches)}</b>",
            f"📸 Gespeicherte Medien: <b>{len(kept_media)}</b> (Verworfen: {len(raw_media) - len(kept_media)})\n"
            f"🎯 Passende Suchaufträge: <b>{len(matches)}</b>",
        )
    )
    if not has_photos:
        summary += ui_t(
            lang,
            "\n📌 <b>Görev Oluşturuldu:</b> Bu portföyün fotoğrafı eklenecek.",
            "\n📌 <b>Aufgabe erstellt:</b> Fotos zu diesem Objekt nachtragen.",
        )
    if archived_raw_count:
        summary += ui_t(
            lang,
            f"\n📥 Ham Arşiv Kanalına yedeklenen: <b>{archived_raw_count}</b>",
            f"\n📥 Im Roh-Archiv gesichert: <b>{archived_raw_count}</b>",
        )
    if notified_customers:
        summary += ui_t(
            lang,
            f" (🔔 {notified_customers} Müşteri Botu abonesine anında bildirim gitti!)",
            f" (🔔 {notified_customers} Suchkunden sofort benachrichtigt!)",
        )

    await query.edit_message_text(
        summary,
        reply_markup=_property_actions_keyboard(prop["id"], uid),
        parse_mode=ParseMode.HTML,
    )
    for k in ("new_prop", "new_prop_media", "survey_keys", "room_queue", "room_idx", "auto_title"):
        context.user_data.pop(k, None)
    return ConversationHandler.END


