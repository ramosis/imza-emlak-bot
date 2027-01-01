from __future__ import annotations

import logging
import re
from pathlib import Path

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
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

from config import settings
from database import db
from typing import Any, Dict, Tuple

from services.formatting import format_price, format_property_card, listing_label, parse_price
from services.normalizer import format_sqm_range, parse_sqm_range
from services.locations import (
    CITIES,
    DEFAULT_CITY,
    DEFAULT_DISTRICT,
    DISTRICTS_BY_CITY,
    KUTAHYA_MERKEZ_NEIGHBORHOODS,
)
from services.notifier import notify_agents
from services.telegram_media import fetch_photo_bytes_from_office_bot, has_media_source

logging.basicConfig(
    format="%(asctime)s [MUSTERI] %(levelname)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Fırsat Alarmı adımları
(A_LISTING_TYPE, A_PROP_TYPE, A_LOCATION, A_ROOMS, A_SQM, A_MAX_PRICE, A_PHONE) = range(7)

# Mülkümü Sat/Kirala adımları (İl -> İlçe -> Mahalle -> Mülk bilgileri sırayla)
(
    S_LISTING_TYPE,
    S_CITY,
    S_DISTRICT,
    S_NEIGHBORHOOD,
    S_PROP_TYPE,
    S_ROOMS,
    S_AREA,
    S_PRICE,
    S_NOTES,
    S_PHONE,
) = range(10, 20)

# Randevu / Geri Arama adımı
CB_PHONE = 25

LAND_TYPES = {"Arsa", "Tarla"}


def _clean_valid_phone(raw: str) -> str:
    digits = re.sub(r"[^\d]", "", raw or "")
    if len(digits) < 10 or len(digits) > 13:
        return ""
    return raw.strip()


def _nav_kb(
    kb: InlineKeyboardMarkup | None = None,
    show_back: bool = True,
    back_cb: str = "c:back",
    cancel_cb: str = "c:cancel",
) -> InlineKeyboardMarkup:
    rows = [list(r) for r in kb.inline_keyboard] if kb else []
    if rows and len(rows[-1]) == 1 and rows[-1][0].callback_data == cancel_cb:
        rows.pop()
    nav_row = []
    if show_back:
        nav_row.append(InlineKeyboardButton("⬅️ Geri Dön", callback_data=back_cb))
    nav_row.append(InlineKeyboardButton("❌ İptal Et", callback_data=cancel_cb))
    rows.append(nav_row)
    return InlineKeyboardMarkup(rows)


def _wiz_reset(context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["cwiz_hist"] = []


def _wiz_push(
    context: ContextTypes.DEFAULT_TYPE,
    state: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = ParseMode.HTML,
) -> None:
    hist = context.user_data.setdefault("cwiz_hist", [])
    hist.append(
        {
            "state": state,
            "text": text,
            "reply_markup": reply_markup,
            "parse_mode": parse_mode,
        }
    )


async def cwiz_back(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    await query.answer()
    hist = context.user_data.get("cwiz_hist") or []
    if len(hist) >= 2:
        hist.pop()
        prev = hist[-1]
        await _safe_edit_or_send(
            query,
            prev["text"],
            reply_markup=prev["reply_markup"],
            parse_mode=prev["parse_mode"],
        )
        return int(prev["state"])
    return await cancel_conv(update, context)


def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⬅️ Geri Dön", callback_data="c:back"),
                InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel"),
            ]
        ]
    )


def _share_phone_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[KeyboardButton("📱 Telefon Numaramı Paylaş", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def _customer_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🏷 Satılık Portföyler", callback_data="c:list:satilik")],
            [InlineKeyboardButton("🔑 Kiralık Portföyler", callback_data="c:list:kiralik")],
            [InlineKeyboardButton("🔔 Fırsat Alarmı Kur", callback_data="c:alarm")],
            [InlineKeyboardButton("🤝 Mülkümü Sat / Kirala", callback_data="c:sell")],
            [InlineKeyboardButton("📞 Danışmana Bağlan", callback_data="c:callback")],
        ]
    )


async def _resolve_customer_photo_input(m: Dict[str, Any]) -> Tuple[Any, bool]:
    """
    (photo_source, needs_cache) döner.
    İlk gösterimde Ofis botunun file_id'sinden RAM'e okur; sonraki gösterimlerde
    Müşteri botunun kendi customer_file_id önbelleğini sıfır indirme ile kullanır.
    """
    cfid = (m.get("customer_file_id") or "").strip()
    if cfid:
        return cfid, False
    ofid = (m.get("telegram_file_id") or "").strip()
    if ofid:
        try:
            raw = await fetch_photo_bytes_from_office_bot(ofid)
            return raw, True
        except Exception as exc:
            logger.warning("Ofis botundan fotoğraf alınamadı (id=%s): %s", m.get("id"), exc)
    fp = (m.get("file_path") or "").strip()
    if fp and Path(fp).exists():
        return Path(fp).read_bytes(), True
    return None, False


async def _safe_edit_or_send(
    query,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = ParseMode.HTML,
) -> None:
    msg = query.message
    if msg and (msg.photo or msg.video or msg.document):
        await msg.reply_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
    else:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode=parse_mode)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (
        f"👋 <b>{settings.office_name}</b>'ne hoş geldiniz!\n\n"
        "• Güncel satılık ve kiralık portföylerimizi inceleyebilir,\n"
        "• Aradığınız kriterlere göre <b>Fırsat Alarmı</b> kurarak yeni ilanlardan ilk siz haberdar olabilir,\n"
        "• Mülkünüzü değerlendirmek için bize hızlıca ulaşabilirsiniz."
    )
    if update.message:
        await update.message.reply_text(text, reply_markup=_customer_menu(), parse_mode=ParseMode.HTML)
    elif update.callback_query:
        await _safe_edit_or_send(
            update.callback_query, text, reply_markup=_customer_menu(), parse_mode=ParseMode.HTML
        )


# -------------------- FIRSAT ALARMI --------------------

async def alarm_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    user = query.from_user
    context.user_data["alarm"] = {
        "telegram_user_id": user.id,
        "client_name": user.full_name,
        "source": "customer_bot",
    }
    _wiz_reset(context)
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🏷 Satılık", callback_data="alt:satilik"),
                InlineKeyboardButton("🔑 Kiralık", callback_data="alt:kiralik"),
            ],
            [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
        ]
    )
    msg = "🔔 <b>Fırsat Alarmı Kur</b>\n\nKriterinize uygun yeni bir portföy eklendiği an size haber verelim!\n\n1/6 — Ne arıyorsunuz?"
    _wiz_push(context, A_LISTING_TYPE, msg, kb, ParseMode.HTML)
    await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return A_LISTING_TYPE


async def alarm_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["alarm"]["listing_type"] = query.data.split(":")[1]
    kb = _nav_kb(
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🏢 Daire", callback_data="apt:Daire"),
                    InlineKeyboardButton("🏡 Villa", callback_data="apt:Villa"),
                ],
                [
                    InlineKeyboardButton("🏗 Arsa", callback_data="apt:Arsa"),
                    InlineKeyboardButton("🌾 Tarla", callback_data="apt:Tarla"),
                ],
                [
                    InlineKeyboardButton("🏪 İşyeri", callback_data="apt:İşyeri"),
                    InlineKeyboardButton("🌐 Farketmez", callback_data="apt:Farketmez"),
                ],
            ]
        )
    )
    msg = "2/6 — Hangi <b>mülk tipini</b> arıyorsunuz?"
    _wiz_push(context, A_PROP_TYPE, msg, kb, ParseMode.HTML)
    await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return A_PROP_TYPE


async def alarm_prop_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["alarm"]["property_type"] = query.data.split(":")[1]
    kb = _nav_kb(
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📍 Kütahya / Merkez", callback_data="aloc:Kütahya:Merkez")],
                [
                    InlineKeyboardButton("Kütahya (Genel)", callback_data="aloc:Kütahya:Farketmez"),
                    InlineKeyboardButton("Eskişehir", callback_data="aloc:Eskişehir:Farketmez"),
                ],
                [
                    InlineKeyboardButton("Bursa", callback_data="aloc:Bursa:Farketmez"),
                    InlineKeyboardButton("Afyonkarahisar", callback_data="aloc:Afyonkarahisar:Farketmez"),
                ],
                [InlineKeyboardButton("🌐 Bölge Farketmez", callback_data="aloc:Farketmez:Farketmez")],
            ]
        )
    )
    msg = "3/6 — Hangi <b>bölgede</b> arıyorsunuz? (veya ilçe/mahalle adını yazın):"
    _wiz_push(context, A_LOCATION, msg, kb, ParseMode.HTML)
    await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return A_LOCATION


async def alarm_location_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    _, city, dist = query.data.split(":")
    context.user_data["alarm"]["city"] = "" if city == "Farketmez" else city
    context.user_data["alarm"]["district"] = "" if dist == "Farketmez" else dist

    if context.user_data["alarm"].get("property_type") in LAND_TYPES:
        context.user_data["alarm"]["rooms"] = ""
        await query.edit_message_text(
            "5/7 — İstenen m² aralığı? (örn: <code>300-600</code>, <code>500+</code>, <code>maks 1000</code> veya <code>farketmez</code>):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return A_SQM

    await query.edit_message_text(
        "4/7 — Oda sayısı tercihiniz? (örn: 3+1 veya <code>farketmez</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return A_ROOMS


async def alarm_location_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    context.user_data["alarm"]["district"] = "" if val.lower() == "farketmez" else val
    if context.user_data["alarm"].get("property_type") in LAND_TYPES:
        context.user_data["alarm"]["rooms"] = ""
        await update.message.reply_text(
            "5/7 — İstenen m² aralığı? (örn: <code>300-600</code>, <code>500+</code>, <code>maks 1000</code> veya <code>farketmez</code>):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return A_SQM
    await update.message.reply_text(
        "4/7 — Oda sayısı tercihiniz? (örn: 3+1 veya <code>farketmez</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return A_ROOMS


async def alarm_rooms(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["alarm"]["rooms"] = update.message.text.strip()
    await update.message.reply_text(
        "5/7 — İstenen <b>Net m²</b> aralığı? (örn: <code>90-140</code>, <code>100+</code>, <code>maks 150</code>; sınırsızsa <code>farketmez</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return A_SQM


async def alarm_sqm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    raw = update.message.text.strip()
    min_s, max_s = parse_sqm_range(raw)
    context.user_data["alarm"]["min_sqm"] = min_s
    context.user_data["alarm"]["max_sqm"] = max_s
    context.user_data["alarm"]["sqm_mode"] = "gross" if "brüt" in raw.lower() or "brut" in raw.lower() else "net"
    await update.message.reply_text(
        "6/7 — Maksimum bütçeniz (TL, örn: 8.5m veya 45bin; sınırsızsa <code>0</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return A_MAX_PRICE


async def alarm_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["alarm"]["max_price"] = parse_price(update.message.text)
    await update.message.reply_text(
        "7/7 — Telefon numaranız (aşağıdaki butona basabilir, elle yazabilir veya geçmek için <code>-</code> yazabilirsiniz):",
        reply_markup=_share_phone_reply_kb(),
        parse_mode=ParseMode.HTML,
    )
    return A_PHONE


async def alarm_finish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message.contact:
        phone = update.message.contact.phone_number
    else:
        val = (update.message.text or "").strip()
        if val == "-":
            phone = ""
        else:
            phone = _clean_valid_phone(val)
            if not phone:
                await update.message.reply_text(
                    "⚠️ Lütfen geçerli bir telefon numarası yazın (örn: <code>0532 123 45 67</code>), "
                    "alttaki <b>📱 Telefon Numaramı Paylaş</b> butonunu kullanın veya geçmek için <code>-</code> yazın:",
                    reply_markup=_share_phone_reply_kb(),
                    parse_mode=ParseMode.HTML,
                )
                return A_PHONE

    context.user_data["alarm"]["phone"] = phone
    req = db.add_client_request(context.user_data.pop("alarm"))

    loc = " / ".join(p for p in [req.get("city"), req.get("district")] if p) or "Farketmez"
    sqm_s = format_sqm_range(req.get("min_sqm", 0), req.get("max_sqm", 0), req.get("sqm_mode", "net"))
    sqm_part = f" | 📐 {sqm_s}" if sqm_s else ""
    await notify_agents(
        f"🔔 <b>Müşteri Botundan Yeni Fırsat Alarmı!</b>\n\n"
        f"👤 {req['client_name']} ({req['phone'] or 'Tel belirtilmedi'})\n"
        f"🏷 {listing_label(req['listing_type'])} {req.get('property_type') or 'Farketmez'}\n"
        f"📍 {loc} | 🛏 {req['rooms'] or 'Farketmez'}{sqm_part}\n"
        f"💰 Maks. Bütçe: {format_price(req['max_price']) if req['max_price'] else 'Sınırsız'}"
    )

    await update.message.reply_text("Kaydedildi!", reply_markup=ReplyKeyboardRemove())
    await update.message.reply_text(
        "✅ <b>Fırsat alarmınız kuruldu!</b>\n\n"
        "Kriterlerinize uygun yeni bir portföy girdiğimiz an buradan anında bildirim alacaksınız.",
        reply_markup=_customer_menu(),
        parse_mode=ParseMode.HTML,
    )
    return ConversationHandler.END


# -------------------- MÜLKÜMÜ SAT / KİRALA --------------------

def _sell_city_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⚡ Hızlı: Kütahya / Merkez", callback_data="scity:quick_km")],
            [
                InlineKeyboardButton("📍 Kütahya", callback_data="scity:idx:0"),
                InlineKeyboardButton("Eskişehir", callback_data="scity:idx:1"),
            ],
            [
                InlineKeyboardButton("Bursa", callback_data="scity:idx:2"),
                InlineKeyboardButton("Afyonkarahisar", callback_data="scity:idx:3"),
            ],
            [InlineKeyboardButton("✍️ Başka İl (Elle Yaz)", callback_data="scity:manual")],
            [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
        ]
    )


def _sell_district_kb(city: str) -> InlineKeyboardMarkup:
    districts = DISTRICTS_BY_CITY.get(city, [])
    rows = []
    pair = []
    for idx, dist in enumerate(districts):
        label = f"📍 {dist}" if (city == DEFAULT_CITY and dist == DEFAULT_DISTRICT) else dist
        pair.append(InlineKeyboardButton(label, callback_data=f"sdist:idx:{idx}"))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([InlineKeyboardButton("✍️ Başka İlçe (Elle Yaz)", callback_data="sdist:manual")])
    rows.append([InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")])
    return InlineKeyboardMarkup(rows)


def _sell_neighborhood_kb(page: int = 0, per_page: int = 14) -> InlineKeyboardMarkup:
    total = len(KUTAHYA_MERKEZ_NEIGHBORHOODS)
    start = page * per_page
    end = min(start + per_page, total)
    rows = []
    pair = []
    for idx in range(start, end):
        pair.append(InlineKeyboardButton(KUTAHYA_MERKEZ_NEIGHBORHOODS[idx], callback_data=f"snb:idx:{idx}"))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Önceki", callback_data=f"snb:page:{page - 1}"))
    if end < total:
        nav.append(InlineKeyboardButton("Sonraki ➡️", callback_data=f"snb:page:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append(
        [
            InlineKeyboardButton("✍️ Elle Yaz", callback_data="snb:manual"),
            InlineKeyboardButton("⏭ Geç", callback_data="snb:skip"),
        ]
    )
    rows.append([InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")])
    return InlineKeyboardMarkup(rows)


def _sell_prop_type_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🏢 Daire", callback_data="spt:Daire"),
                InlineKeyboardButton("🏡 Villa", callback_data="spt:Villa"),
            ],
            [
                InlineKeyboardButton("🏗 Arsa", callback_data="spt:Arsa"),
                InlineKeyboardButton("🌾 Tarla", callback_data="spt:Tarla"),
            ],
            [InlineKeyboardButton("🏪 İşyeri", callback_data="spt:İşyeri")],
            [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
        ]
    )


def _sell_rooms_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("1+1", callback_data="srm:1+1"),
                InlineKeyboardButton("2+1", callback_data="srm:2+1"),
                InlineKeyboardButton("3+1", callback_data="srm:3+1"),
            ],
            [
                InlineKeyboardButton("4+1", callback_data="srm:4+1"),
                InlineKeyboardButton("5+1", callback_data="srm:5+1"),
                InlineKeyboardButton("Stüdyo / Diğer", callback_data="srm:Diğer"),
            ],
            [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
        ]
    )


async def sell_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    user = query.from_user
    context.user_data["sell"] = {"telegram_user_id": user.id, "name": user.full_name}
    _wiz_reset(context)
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🏷 Satmak İstiyorum", callback_data="slt:satilik")],
            [InlineKeyboardButton("🔑 Kiraya Vermek İstiyorum", callback_data="slt:kiralik")],
            [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
        ]
    )
    msg = "🤝 <b>Mülkümü Değerlendir</b>\n\n1/10 — İşlem türünü seçin:"
    _wiz_push(context, S_LISTING_TYPE, msg, kb, ParseMode.HTML)
    await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return S_LISTING_TYPE


async def sell_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["sell"]["listing_type"] = query.data.split(":")[1]
    kb = _nav_kb(_sell_city_kb())
    msg = "2/10 — Mülkünüzün bulunduğu <b>İl</b>'i seçin (veya yazın):"
    _wiz_push(context, S_CITY, msg, kb, ParseMode.HTML)
    await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return S_CITY


async def sell_city_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    if data == "scity:quick_km":
        context.user_data["sell"]["city"] = DEFAULT_CITY
        context.user_data["sell"]["district_only"] = DEFAULT_DISTRICT
        await query.edit_message_text(
            "4/10 — <b>Kütahya / Merkez Mahalle</b> seçin (veya elle yazın):",
            reply_markup=_sell_neighborhood_kb(page=0),
            parse_mode=ParseMode.HTML,
        )
        return S_NEIGHBORHOOD
    if data == "scity:manual":
        await query.edit_message_text(
            "2/10 — <b>İl</b> adını yazın:",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return S_CITY
    idx = int(data.split(":")[2])
    city = CITIES[idx] if 0 <= idx < len(CITIES) else DEFAULT_CITY
    context.user_data["sell"]["city"] = city
    await query.edit_message_text(
        f"3/10 — <b>{city}</b> için <b>İlçe</b> seçin (veya yazın):",
        reply_markup=_sell_district_kb(city),
        parse_mode=ParseMode.HTML,
    )
    return S_DISTRICT


async def sell_city_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    city = update.message.text.strip()
    context.user_data["sell"]["city"] = city
    if city in DISTRICTS_BY_CITY:
        await update.message.reply_text(
            f"3/10 — <b>{city}</b> için <b>İlçe</b> seçin (veya yazın):",
            reply_markup=_sell_district_kb(city),
            parse_mode=ParseMode.HTML,
        )
    else:
        await update.message.reply_text(
            f"3/10 — <b>{city}</b> için <b>İlçe</b> adını yazın:",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
    return S_DISTRICT


async def sell_district_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    city = context.user_data["sell"].get("city", DEFAULT_CITY)
    if data == "sdist:manual":
        await query.edit_message_text(
            f"3/10 — <b>{city}</b> için <b>İlçe</b> adını yazın:",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return S_DISTRICT
    idx = int(data.split(":")[2])
    districts = DISTRICTS_BY_CITY.get(city, [])
    district = districts[idx] if 0 <= idx < len(districts) else DEFAULT_DISTRICT
    context.user_data["sell"]["district_only"] = district
    if city == DEFAULT_CITY and district == DEFAULT_DISTRICT:
        await query.edit_message_text(
            "4/10 — <b>Kütahya / Merkez Mahalle</b> seçin (veya elle yazın):",
            reply_markup=_sell_neighborhood_kb(page=0),
            parse_mode=ParseMode.HTML,
        )
    else:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("⏭ Mahalle Bilgisini Geç", callback_data="snb:skip")],
                [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
            ]
        )
        await query.edit_message_text(
            f"4/10 — <b>{city} / {district}</b> için <b>Mahalle / Semt</b> yazın:",
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
    return S_NEIGHBORHOOD


async def sell_district_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    district = update.message.text.strip()
    city = context.user_data["sell"].get("city", DEFAULT_CITY)
    context.user_data["sell"]["district_only"] = district
    if city == DEFAULT_CITY and district.lower() == DEFAULT_DISTRICT.lower():
        context.user_data["sell"]["district_only"] = DEFAULT_DISTRICT
        await update.message.reply_text(
            "4/10 — <b>Kütahya / Merkez Mahalle</b> seçin (veya elle yazın):",
            reply_markup=_sell_neighborhood_kb(page=0),
            parse_mode=ParseMode.HTML,
        )
    else:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("⏭ Mahalle Bilgisini Geç", callback_data="snb:skip")],
                [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
            ]
        )
        await update.message.reply_text(
            f"4/10 — <b>{city} / {district}</b> için <b>Mahalle / Semt</b> yazın:",
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
    return S_NEIGHBORHOOD


async def sell_neighborhood_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    if data.startswith("snb:page:"):
        page = int(data.split(":")[2])
        await query.edit_message_reply_markup(reply_markup=_sell_neighborhood_kb(page=page))
        return S_NEIGHBORHOOD
    if data == "snb:manual":
        await query.edit_message_text(
            "4/10 — <b>Mahalle / Semt</b> adını yazın (geçmek için <code>-</code>):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return S_NEIGHBORHOOD
    if data == "snb:skip":
        context.user_data["sell"]["neighborhood"] = ""
    else:
        idx = int(data.split(":")[2])
        nb = KUTAHYA_MERKEZ_NEIGHBORHOODS[idx] if 0 <= idx < len(KUTAHYA_MERKEZ_NEIGHBORHOODS) else ""
        context.user_data["sell"]["neighborhood"] = nb

    await query.edit_message_text(
        "5/10 — <b>Mülk tipini</b> seçin:",
        reply_markup=_sell_prop_type_kb(),
        parse_mode=ParseMode.HTML,
    )
    return S_PROP_TYPE


async def sell_neighborhood_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    context.user_data["sell"]["neighborhood"] = "" if val == "-" else val
    await update.message.reply_text(
        "5/10 — <b>Mülk tipini</b> seçin:",
        reply_markup=_sell_prop_type_kb(),
        parse_mode=ParseMode.HTML,
    )
    return S_PROP_TYPE


async def sell_prop_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    ptype = query.data.split(":")[1]
    context.user_data["sell"]["property_type"] = ptype
    if ptype in LAND_TYPES:
        context.user_data["sell"]["rooms"] = ""
        await query.edit_message_text(
            "7/10 — <b>Metrekare (m²)</b> bilgisini yazın (örn: 500, 3500; bilmiyorsanız <code>-</code>):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return S_AREA
    await query.edit_message_text(
        "6/10 — <b>Oda sayısını</b> seçin (veya yazın, örn: 3+2):",
        reply_markup=_sell_rooms_kb(),
        parse_mode=ParseMode.HTML,
    )
    return S_ROOMS


async def sell_rooms_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["sell"]["rooms"] = query.data.split(":")[1]
    await query.edit_message_text(
        "7/10 — Yaklaşık <b>metrekare (m²)</b> yazın (örn: 145; bilmiyorsanız <code>-</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return S_AREA


async def sell_rooms_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["sell"]["rooms"] = update.message.text.strip()
    await update.message.reply_text(
        "7/10 — Yaklaşık <b>metrekare (m²)</b> yazın (örn: 145; bilmiyorsanız <code>-</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return S_AREA


async def sell_area(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    context.user_data["sell"]["area"] = "" if val == "-" else val
    await update.message.reply_text(
        "8/10 — Beklediğiniz <b>fiyatı (TL)</b> yazın (örn: 4.5m veya 4500000; görüşülecekse <code>-</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return S_PRICE


async def sell_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    if val == "-":
        context.user_data["sell"]["price_txt"] = "Görüşülecek"
    else:
        p = parse_price(val)
        context.user_data["sell"]["price_txt"] = format_price(p) if p > 0 else val
    await update.message.reply_text(
        "9/10 — Eklemek istediğiniz <b>not / kat / bina yaşı</b> (geçmek için <code>-</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return S_NOTES


async def sell_notes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    context.user_data["sell"]["notes"] = "" if val == "-" else val
    await update.message.reply_text(
        "10/10 — Size ulaşabileceğimiz geçerli telefon numarasını yazın veya alttaki <b>📱 Telefon Numaramı Paylaş</b> butonuna basın:",
        reply_markup=_share_phone_reply_kb(),
        parse_mode=ParseMode.HTML,
    )
    return S_PHONE


async def sell_finish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message.contact:
        phone = update.message.contact.phone_number
    else:
        phone = _clean_valid_phone(update.message.text or "")
        if not phone:
            await update.message.reply_text(
                "⚠️ Geçerli bir telefon numarası gerekli (en az 10 rakam, örn: <code>0532 123 45 67</code>) "
                "veya alttaki <b>📱 Telefon Numaramı Paylaş</b> butonuna basın:",
                reply_markup=_share_phone_reply_kb(),
                parse_mode=ParseMode.HTML,
            )
            return S_PHONE

    s = context.user_data.pop("sell")
    loc_parts = [s.get("city", ""), s.get("district_only", ""), s.get("neighborhood", "")]
    loc_str = " / ".join(p for p in loc_parts if p) or "-"
    detail_parts = [
        f"Tip: {s.get('property_type', '-')}",
        f"Oda: {s['rooms']}" if s.get("rooms") else "",
        f"Alan: {s['area']} m²" if s.get("area") else "",
        f"Beklenen Fiyat: {s.get('price_txt', '-')}",
        f"Not: {s['notes']}" if s.get("notes") else "",
    ]
    details_str = " | ".join(x for x in detail_parts if x)

    lead = db.add_seller_lead(
        {
            "telegram_user_id": s.get("telegram_user_id", 0),
            "name": s.get("name", "Müşteri"),
            "phone": phone,
            "listing_type": s.get("listing_type", "satilik"),
            "district": loc_str,
            "details": details_str,
        }
    )

    await notify_agents(
        f"🤝 <b>YENİ MÜLK SAHİBİ BAŞVURUSU!</b>\n\n"
        f"👤 {lead['name']}\n"
        f"📞 {lead['phone']}\n"
        f"🏷 {listing_label(lead['listing_type'])}\n"
        f"📍 {lead['district']}\n"
        f"📝 {lead['details']}"
    )

    await update.message.reply_text("Bilgileriniz alındı!", reply_markup=ReplyKeyboardRemove())
    await update.message.reply_text(
        "✅ Talebiniz danışman ekibimize iletildi. En kısa sürede sizi arayacağız!",
        reply_markup=_customer_menu(),
    )
    return ConversationHandler.END


# -------------------- DANIŞMANA BAĞLAN --------------------

async def callback_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    prop_code = query.data.split(":")[2] if query.data.count(":") >= 2 else ""
    context.user_data["cb_prop_code"] = prop_code
    extra = f" (Portföy: <b>{prop_code}</b>)" if prop_code else ""
    await query.message.reply_text(
        f"📞 <b>Danışmana Bağlan{extra}</b>\n\n"
        "Telefon numaranızı yazın veya alttaki <b>📱 Telefon Numaramı Paylaş</b> butonuna basın, danışmanımız sizi hemen arasın:",
        reply_markup=_share_phone_reply_kb(),
        parse_mode=ParseMode.HTML,
    )
    return CB_PHONE


async def callback_finish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.effective_user
    if update.message.contact:
        note = update.message.contact.phone_number
    else:
        raw = (update.message.text or "").strip()
        if not _clean_valid_phone(raw):
            await update.message.reply_text(
                "⚠️ Lütfen geçerli bir telefon numarası yazın (örn: <code>0532 123 45 67</code>) "
                "veya alttaki butona basın:",
                reply_markup=_share_phone_reply_kb(),
                parse_mode=ParseMode.HTML,
            )
            return CB_PHONE
        note = raw

    prop_code = context.user_data.pop("cb_prop_code", "")
    await notify_agents(
        f"📞 <b>GERİ ARAMA / RANDEVU TALEBİ!</b>\n\n"
        f"👤 {user.full_name if user else 'Müşteri'}\n"
        f"🔖 Portföy: {prop_code or 'Genel bilgi'}\n"
        f"📞 Telefon / Not: {note}"
    )

    await update.message.reply_text("Talebiniz iletildi!", reply_markup=ReplyKeyboardRemove())
    await update.message.reply_text(
        "✅ Talebiniz alındı! Danışmanımız en kısa sürede sizinle iletişime geçecek.",
        reply_markup=_customer_menu(),
    )
    return ConversationHandler.END


async def cancel_conv(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer("İptal edildi.")
        await _safe_edit_or_send(update.callback_query, "İşlem iptal edildi.", reply_markup=_customer_menu())
    elif update.message:
        await update.message.reply_text("İşlem iptal edildi.", reply_markup=ReplyKeyboardRemove())
        await update.message.reply_text("Ana Menü:", reply_markup=_customer_menu())
    return ConversationHandler.END


# -------------------- PORTFÖY LİSTELEME --------------------

async def handle_customer_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    data = query.data

    if data == "c:home":
        await cmd_start(update, context)
        return

    if data.startswith("c:list:"):
        lt = data.split(":")[2]
        props = db.list_properties(status="aktif", listing_type=lt, limit=15)
        if not props:
            await query.edit_message_text(
                f"Şu an aktif {listing_label(lt).lower()} portföyümüz listelenmedi.\n"
                "🔔 <b>Fırsat Alarmı</b> kurarak yeni ilan eklendiği an haberdar olabilirsiniz!",
                reply_markup=_customer_menu(),
                parse_mode=ParseMode.HTML,
            )
            return

        buttons = [
            [
                InlineKeyboardButton(
                    f"{p['district']} | {p['rooms'] or p['property_type']} | {format_price(p['price'])}",
                    callback_data=f"c:view:{p['id']}",
                )
            ]
            for p in props
        ]
        buttons.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="c:home")])
        await query.edit_message_text(
            f"🏠 <b>Aktif {listing_label(lt)} Portföylerimiz ({len(props)})</b>\nİncelemek istediğiniz ilanı seçin:",
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("c:view:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop or prop["status"] != "aktif":
            await _safe_edit_or_send(query, "Bu ilan artık aktif değil.", reply_markup=_customer_menu())
            return

        media = db.get_property_media(prop_id)
        photos = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        buttons = []
        if len(photos) > 1:
            buttons.append(
                [InlineKeyboardButton(f"📸 Tüm Fotoğrafları Gör ({len(photos)})", callback_data=f"c:photos:{prop_id}")]
            )
        buttons.append(
            [InlineKeyboardButton("📞 Bu İlan İçin Randevu / Bilgi İste", callback_data=f"c:callback:{prop['code']}")]
        )
        buttons.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="c:home")])
        kb = InlineKeyboardMarkup(buttons)

        card = format_property_card(prop, include_owner=False)
        if photos:
            src, needs_cache = await _resolve_customer_photo_input(photos[0])
            if src is not None:
                sent_msg = await context.bot.send_photo(
                    chat_id=query.message.chat_id,
                    photo=src,
                    caption=card,
                    reply_markup=kb,
                    parse_mode=ParseMode.HTML,
                )
                if needs_cache and sent_msg.photo:
                    db.update_media_customer_file_id(photos[0]["id"], sent_msg.photo[-1].file_id)
                return
        await _safe_edit_or_send(query, card, reply_markup=kb, parse_mode=ParseMode.HTML)
        return

    if data.startswith("c:photos:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop or prop["status"] != "aktif":
            await _safe_edit_or_send(query, "Bu ilan artık aktif değil.", reply_markup=_customer_menu())
            return

        media = db.get_property_media(prop_id)
        photos = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        if not photos:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="Bu ilana ait fotoğraf bulunamadı.",
                reply_markup=_customer_menu(),
            )
            return

        chat_id = query.message.chat_id
        for start in range(0, len(photos), 10):
            chunk = photos[start : start + 10]
            resolved = []
            for m in chunk:
                src, needs_cache = await _resolve_customer_photo_input(m)
                if src is not None:
                    resolved.append((m, src, needs_cache))
            if not resolved:
                continue
            if len(resolved) == 1:
                m0, src0, nc0 = resolved[0]
                sent_p = await context.bot.send_photo(
                    chat_id=chat_id,
                    photo=src0,
                    caption=f"📸 {prop['code']} — {m0.get('room_label') or 'Fotoğraf'}",
                )
                if nc0 and sent_p.photo:
                    db.update_media_customer_file_id(m0["id"], sent_p.photo[-1].file_id)
            else:
                group = []
                for idx, (m, src, _) in enumerate(resolved):
                    cap = None
                    if idx == 0:
                        cap = f"📸 {prop['code']} — {prop['title']} ({start + 1}-{start + len(resolved)}/{len(photos)})"
                    group.append(InputMediaPhoto(media=src, caption=cap))
                msgs = await context.bot.send_media_group(chat_id=chat_id, media=group)
                for (m, _, nc), sent_m in zip(resolved, msgs):
                    if nc and sent_m.photo:
                        db.update_media_customer_file_id(m["id"], sent_m.photo[-1].file_id)

        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📞 Bu İlan İçin Randevu / Bilgi İste", callback_data=f"c:callback:{prop['code']}")],
                [InlineKeyboardButton("⬅️ Ana Menü", callback_data="c:home")],
            ]
        )
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"🏠 <b>{prop['code']}</b> — Toplam <b>{len(photos)}</b> fotoğraf gönderildi.",
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return


def build_customer_app() -> Application:
    if not settings.customer_bot_token or "BURAYA_" in settings.customer_bot_token:
        raise RuntimeError("CUSTOMER_BOT_TOKEN .env dosyasında tanımlı değil.")

    app = Application.builder().token(settings.customer_bot_token).build()

    alarm_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(alarm_start, pattern="^c:alarm$")],
        states={
            A_LISTING_TYPE: [CallbackQueryHandler(alarm_type, pattern="^alt:")],
            A_PROP_TYPE: [CallbackQueryHandler(alarm_prop_type, pattern="^apt:")],
            A_LOCATION: [
                CallbackQueryHandler(alarm_location_cb, pattern="^aloc:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, alarm_location_text),
            ],
            A_ROOMS: [MessageHandler(filters.TEXT & ~filters.COMMAND, alarm_rooms)],
            A_SQM: [MessageHandler(filters.TEXT & ~filters.COMMAND, alarm_sqm)],
            A_MAX_PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, alarm_price)],
            A_PHONE: [MessageHandler((filters.TEXT | filters.CONTACT) & ~filters.COMMAND, alarm_finish)],
        },
        fallbacks=[
            CallbackQueryHandler(cwiz_back, pattern="^c:back$"),
            CallbackQueryHandler(cancel_conv, pattern="^c:cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    sell_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(sell_start, pattern="^c:sell$")],
        states={
            S_LISTING_TYPE: [CallbackQueryHandler(sell_type, pattern="^slt:")],
            S_CITY: [
                CallbackQueryHandler(sell_city_cb, pattern="^scity:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, sell_city_text),
            ],
            S_DISTRICT: [
                CallbackQueryHandler(sell_district_cb, pattern="^sdist:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, sell_district_text),
            ],
            S_NEIGHBORHOOD: [
                CallbackQueryHandler(sell_neighborhood_cb, pattern="^snb:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, sell_neighborhood_text),
            ],
            S_PROP_TYPE: [CallbackQueryHandler(sell_prop_type, pattern="^spt:")],
            S_ROOMS: [
                CallbackQueryHandler(sell_rooms_cb, pattern="^srm:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, sell_rooms_text),
            ],
            S_AREA: [MessageHandler(filters.TEXT & ~filters.COMMAND, sell_area)],
            S_PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, sell_price)],
            S_NOTES: [MessageHandler(filters.TEXT & ~filters.COMMAND, sell_notes)],
            S_PHONE: [MessageHandler((filters.TEXT | filters.CONTACT) & ~filters.COMMAND, sell_finish)],
        },
        fallbacks=[
            CallbackQueryHandler(cwiz_back, pattern="^c:back$"),
            CallbackQueryHandler(cancel_conv, pattern="^c:cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    cb_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(callback_start, pattern="^c:callback")],
        states={
            CB_PHONE: [MessageHandler((filters.TEXT | filters.CONTACT) & ~filters.COMMAND, callback_finish)],
        },
        fallbacks=[
            CallbackQueryHandler(cancel_conv, pattern="^c:cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(alarm_conv)
    app.add_handler(sell_conv)
    app.add_handler(cb_conv)
    app.add_handler(CallbackQueryHandler(handle_customer_callbacks))
    return app


if __name__ == "__main__":
    logger.info("Müşteri Botu başlatılıyor...")
    build_customer_app().run_polling()
