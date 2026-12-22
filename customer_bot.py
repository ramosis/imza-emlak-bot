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
from services.notifier import notify_agents
from services.telegram_media import fetch_photo_bytes_from_office_bot, has_media_source

logging.basicConfig(
    format="%(asctime)s [MUSTERI] %(levelname)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Fırsat Alarmı adımları
(A_LISTING_TYPE, A_PROP_TYPE, A_LOCATION, A_ROOMS, A_MAX_PRICE, A_PHONE) = range(6)

# Mülkümü Sat/Kirala adımları
(S_LISTING_TYPE, S_DISTRICT, S_DETAILS, S_PHONE) = range(10, 14)

# Randevu / Geri Arama adımı
CB_PHONE = 20

LAND_TYPES = {"Arsa", "Tarla"}


def _clean_valid_phone(raw: str) -> str:
    digits = re.sub(r"[^\d]", "", raw or "")
    if len(digits) < 10 or len(digits) > 13:
        return ""
    return raw.strip()


def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")]])


def _share_phone_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[KeyboardButton("📱 Telefon Numaramı Paylaş", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def _customer_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🏷 Satılık Portföyler", callback_data="c:list:satilik"),
                InlineKeyboardButton("🔑 Kiralık Portföyler", callback_data="c:list:kiralik"),
            ],
            [
                InlineKeyboardButton("🔔 Fırsat Alarmı Kur", callback_data="c:alarm"),
            ],
            [
                InlineKeyboardButton("🤝 Mülkümü Sat / Kirala", callback_data="c:sell"),
                InlineKeyboardButton("📞 Danışmana Bağlan", callback_data="c:callback"),
            ],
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
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🏷 Satılık", callback_data="alt:satilik"),
                InlineKeyboardButton("🔑 Kiralık", callback_data="alt:kiralik"),
            ],
            [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
        ]
    )
    await query.edit_message_text(
        "🔔 <b>Fırsat Alarmı Kur</b>\n\nKriterinize uygun yeni bir portföy eklendiği an size haber verelim!\n\n1/6 — Ne arıyorsunuz?",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return A_LISTING_TYPE


async def alarm_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["alarm"]["listing_type"] = query.data.split(":")[1]
    kb = InlineKeyboardMarkup(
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
            [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
        ]
    )
    await query.edit_message_text("2/6 — Hangi <b>mülk tipini</b> arıyorsunuz?", reply_markup=kb, parse_mode=ParseMode.HTML)
    return A_PROP_TYPE


async def alarm_prop_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["alarm"]["property_type"] = query.data.split(":")[1]
    kb = InlineKeyboardMarkup(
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
            [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
        ]
    )
    await query.edit_message_text(
        "3/6 — Hangi <b>bölgede</b> arıyorsunuz? (veya ilçe/mahalle adını yazın):",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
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
            "5/6 — Maksimum bütçeniz (TL, örn: 4.5m; sınırsızsa <code>0</code>):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return A_MAX_PRICE

    await query.edit_message_text(
        "4/6 — Oda sayısı tercihiniz? (örn: 3+1 veya <code>farketmez</code>):",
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
            "5/6 — Maksimum bütçeniz (TL, örn: 4.5m; sınırsızsa <code>0</code>):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return A_MAX_PRICE
    await update.message.reply_text(
        "4/6 — Oda sayısı tercihiniz? (örn: 3+1 veya <code>farketmez</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return A_ROOMS


async def alarm_rooms(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["alarm"]["rooms"] = update.message.text.strip()
    await update.message.reply_text(
        "5/6 — Maksimum bütçeniz (TL, örn: 8.5m veya 45bin; sınırsızsa <code>0</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return A_MAX_PRICE


async def alarm_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["alarm"]["max_price"] = parse_price(update.message.text)
    await update.message.reply_text(
        "6/6 — Telefon numaranız (aşağıdaki butona basabilir, elle yazabilir veya geçmek için <code>-</code> yazabilirsiniz):",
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
    await notify_agents(
        f"🔔 <b>Müşteri Botundan Yeni Fırsat Alarmı!</b>\n\n"
        f"👤 {req['client_name']} ({req['phone'] or 'Tel belirtilmedi'})\n"
        f"🏷 {listing_label(req['listing_type'])} {req.get('property_type') or 'Farketmez'}\n"
        f"📍 {loc} | 🛏 {req['rooms'] or 'Farketmez'}\n"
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

async def sell_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    user = query.from_user
    context.user_data["sell"] = {"telegram_user_id": user.id, "name": user.full_name}
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🏷 Satmak İstiyorum", callback_data="slt:satilik"),
                InlineKeyboardButton("🔑 Kiraya Vermek İstiyorum", callback_data="slt:kiralik"),
            ],
            [InlineKeyboardButton("❌ İptal Et", callback_data="c:cancel")],
        ]
    )
    await query.edit_message_text("🤝 <b>Mülkümü Değerlendir</b>\n\n1/4 — İşlem türünü seçin:", reply_markup=kb, parse_mode=ParseMode.HTML)
    return S_LISTING_TYPE


async def sell_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["sell"]["listing_type"] = query.data.split(":")[1]
    await query.edit_message_text("2/4 — Mülkünüz hangi ilçe / mahallede?", reply_markup=_cancel_kb())
    return S_DISTRICT


async def sell_district(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["sell"]["district"] = update.message.text.strip()
    await update.message.reply_text(
        "3/4 — Kısaca mülk bilgilerini yazın (tip, oda sayısı, m², beklediğiniz fiyat vb.):",
        reply_markup=_cancel_kb(),
    )
    return S_DETAILS


async def sell_details(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["sell"]["details"] = update.message.text.strip()
    await update.message.reply_text(
        "4/4 — Size ulaşabileceğimiz geçerli telefon numarasını yazın veya alttaki <b>📱 Telefon Numaramı Paylaş</b> butonuna basın:",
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

    context.user_data["sell"]["phone"] = phone
    lead = db.add_seller_lead(context.user_data.pop("sell"))

    await notify_agents(
        f"🤝 <b>YENİ MÜLK SAHİBİ BAŞVURUSU!</b>\n\n"
        f"👤 {lead['name']}\n"
        f"📞 {lead['phone']}\n"
        f"🏷 {listing_label(lead['listing_type'])} | 📍 {lead['district']}\n"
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
            A_MAX_PRICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, alarm_price)],
            A_PHONE: [MessageHandler((filters.TEXT | filters.CONTACT) & ~filters.COMMAND, alarm_finish)],
        },
        fallbacks=[
            CallbackQueryHandler(cancel_conv, pattern="^c:cancel$"),
            CommandHandler("iptal", cancel_conv),
        ],
        per_message=False,
    )

    sell_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(sell_start, pattern="^c:sell$")],
        states={
            S_LISTING_TYPE: [CallbackQueryHandler(sell_type, pattern="^slt:")],
            S_DISTRICT: [MessageHandler(filters.TEXT & ~filters.COMMAND, sell_district)],
            S_DETAILS: [MessageHandler(filters.TEXT & ~filters.COMMAND, sell_details)],
            S_PHONE: [MessageHandler((filters.TEXT | filters.CONTACT) & ~filters.COMMAND, sell_finish)],
        },
        fallbacks=[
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
