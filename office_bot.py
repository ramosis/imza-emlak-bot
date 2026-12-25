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

logging.basicConfig(
    format="%(asctime)s [OFIS] %(levelname)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Portföy ekleme adımları
(
    P_LISTING_TYPE,
    P_PROP_TYPE,
    P_CITY,
    P_DISTRICT,
    P_NEIGHBORHOOD,
    P_ROOMS,
    P_AREA,
    P_FLOOR,
    P_PRICE,
    P_SURVEY,
    P_TITLE,
    P_OWNER,
    P_MEDIA,
) = range(13)

# Müşteri talebi ekleme adımları
(
    R_NAME,
    R_PHONE,
    R_LISTING_TYPE,
    R_PROP_TYPE,
    R_LOCATION,
    R_ROOMS,
    R_MAX_PRICE,
) = range(20, 27)

# Arama, Özel Reels, Sonradan Medya Ekleme, Hızlı Düzenleme, Kayıt ve FSBO adımları
SEARCH_QUERY = 40
CUSTOM_REELS_MEDIA = 50
ADD_MORE_MEDIA = 60
EDIT_PROP_VALUE = 70
(REG_NAME, REG_PHONE) = (80, 81)
(F_URL_OR_DIST, F_OWNER, F_PHONE, F_PTYPE, F_PRICE, F_STATUS, F_REMINDER) = range(90, 97)

QUICK_ROOM_TAGS = [
    "Salon",
    "Mutfak",
    "Yatak Odası",
    "Banyo",
    "Ebeveyn Banyosu",
    "Balkon",
    "Teras",
    "Kiler",
    "Alaturka WC",
    "Bina Dışı / Manzara",
    "Yol / Cephe",
    "Parsel / Harita",
    "Genel",
]

# Konut / İşyeri çoklu seçim anket maddeleri (kod -> görünen ad)
SURVEY_ITEMS: List[Tuple[str, str]] = [
    ("kiler", "Kiler"),
    ("alaturka_wc", "Alaturka WC"),
    ("ebeveyn_banyo", "Ebeveyn Banyosu"),
    ("giyinme", "Giyinme Odası"),
    ("balkon", "Balkon"),
    ("teras", "Teras"),
    ("otopark", "Kapalı Otopark"),
    ("asansor", "Asansör"),
    ("site", "Site İçi"),
    ("havuz", "Havuz"),
    ("deniz", "Deniz Manzaralı"),
    ("yerden_isitma", "Yerden Isıtma"),
    ("esyali", "Eşyalı"),
    ("krediye_uygun", "Krediye Uygun"),
]

# Arsa / Tarla çoklu seçim anket maddeleri
LAND_SURVEY_ITEMS: List[Tuple[str, str]] = [
    ("mustakil_tapu", "Müstakil Tapu"),
    ("hisseli_tapu", "Hisseli Tapu"),
    ("imarli", "İmarlı"),
    ("konut_imar", "Konut İmarlı"),
    ("ticari_imar", "Ticari İmarlı"),
    ("sanayi_imar", "Sanayi İmarlı"),
    ("yola_cephe", "Yola Cepheli"),
    ("kose_parsel", "Köşe Parsel"),
    ("elektrik", "Elektrik Var"),
    ("su", "Su Var"),
    ("dogalgaz", "Doğalgaz Var"),
    ("altyapi", "Altyapı Hazır"),
    ("takas", "Takasa Uygun"),
    ("kredi_arsa", "Krediye Uygun"),
]

SURVEY_LABEL_MAP = dict(SURVEY_ITEMS + LAND_SURVEY_ITEMS)
LAND_TYPES = {"Arsa", "Tarla"}

# Hızlı Reels'te otomatik hariç tutulacak servis alanları
EXCLUDED_QUICK_REELS_ROOMS = {"alaturka wc", "kiler"}


def _is_authorized(user_id: int) -> bool:
    return db.is_approved_agent(user_id)


def _cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⬅️ Geri Dön", callback_data="wiz:back"),
                InlineKeyboardButton("❌ İptal Et", callback_data="cancel"),
            ]
        ]
    )


def _build_room_queue(prop_type: str, rooms: str, survey_keys: List[str]) -> List[str]:
    """Seçilen mülk tipi, oda sayısı ve anket maddelerine göre dinamik fotoğraf çekim listesi üretir."""
    if prop_type in LAND_TYPES:
        return ["Genel Görünüm", "Yol / Cephe", "Çevre / Manzara", "Parsel / Harita"]
    if prop_type == "İşyeri":
        return ["Genel Görünüm", "İç Mekan / Detay", "Cephe / Çevre"]

    bedroom_count = 0
    if "+" in rooms:
        try:
            bedroom_count = int(rooms.split("+")[0].strip())
        except ValueError:
            bedroom_count = 2
    elif prop_type == "Villa":
        bedroom_count = 4

    queue: List[str] = ["Salon", "Mutfak"]
    if bedroom_count >= 1:
        queue.append("1. Oda (Ebeveyn)")
        if "ebeveyn_banyo" in survey_keys:
            queue.append("Ebeveyn Banyosu")
        if "giyinme" in survey_keys:
            queue.append("Giyinme Odası")
    for idx in range(2, min(bedroom_count, 6) + 1):
        queue.append(f"{idx}. Oda")

    queue.append("Banyo")
    if "alaturka_wc" in survey_keys:
        queue.append("Alaturka WC")
    if "kiler" in survey_keys:
        queue.append("Kiler")
    if "balkon" in survey_keys:
        queue.append("Balkon")
    if "teras" in survey_keys:
        queue.append("Teras")

    queue.append("Bina Dışı / Manzara")
    return queue


def _track_msg(context: ContextTypes.DEFAULT_TYPE, message_id: int) -> None:
    if not message_id:
        return
    tracked: List[int] = context.chat_data.setdefault("tracked_msgs", [])
    if message_id not in tracked:
        tracked.append(message_id)


async def _track_incoming_middleware(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Özel sohbetteki tüm gelen mesajları 'Sohbeti Temizle' özelliği için takip eder."""
    if update.effective_chat and update.effective_chat.type == "private":
        if update.message:
            _track_msg(context, update.message.message_id)
        elif update.callback_query and update.callback_query.message:
            _track_msg(context, update.callback_query.message.message_id)


async def handle_channel_bind(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Özel kanallarda /ham_arsiv veya /islenmis_arsiv yazınca kanal ID'sini otomatik .env'ye bağlar."""
    post = update.channel_post
    if not post or not post.text:
        return
    cmd = post.text.strip().lower().split()[0]
    chat_id = post.chat_id

    if cmd == "/ham_arsiv":
        settings.raw_archive_channel_id = chat_id
        update_env_var("RAW_ARCHIVE_CHANNEL_ID", str(chat_id))
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"✅ Bu kanal <b>Ham Medya Arşivi</b> olarak bağlandı!\nKanal ID: <code>{chat_id}</code>",
            parse_mode=ParseMode.HTML,
        )
    elif cmd == "/islenmis_arsiv":
        settings.processed_archive_channel_id = chat_id
        update_env_var("PROCESSED_ARCHIVE_CHANNEL_ID", str(chat_id))
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"✅ Bu kanal <b>İşlenmiş İçerik & Reels Arşivi</b> olarak bağlandı!\nKanal ID: <code>{chat_id}</code>",
            parse_mode=ParseMode.HTML,
        )
    elif cmd == "/inceleme_kanali":
        settings.review_channel_id = chat_id
        update_env_var("REVIEW_CHANNEL_ID", str(chat_id))
        await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"✅ Bu kanal <b>İlan İnceleme & FSBO Arama Kanalı</b> olarak bağlandı!\n"
                f"Kanal ID: <code>{chat_id}</code>\n\n"
                "Artık Chrome eklentisinden veya sohbetten gelen yeni ilanlar fotoğraflarıyla buraya tek tek düşecek."
            ),
            parse_mode=ParseMode.HTML,
        )


async def _clear_chat_history(
    bot, chat_id: int, context: ContextTypes.DEFAULT_TYPE, last_message_id: int = 0
) -> None:
    tracked = set(context.chat_data.get("tracked_msgs", []))
    if last_message_id > 0:
        for mid in range(max(1, last_message_id - 80), last_message_id + 1):
            tracked.add(mid)
    context.chat_data["tracked_msgs"] = []
    all_ids = sorted(tracked, reverse=True)
    # 100'erli gruplar halinde toplu sil (Telegram API limiti)
    for i in range(0, len(all_ids), 100):
        chunk = all_ids[i : i + 100]
        try:
            await bot.delete_messages(chat_id=chat_id, message_ids=chunk)
        except Exception:
            for mid in chunk:
                try:
                    await bot.delete_message(chat_id=chat_id, message_id=mid)
                except Exception:
                    pass


def _get_mini_app_url(uid: int) -> str:
    if not settings.ingest_api_key:
        return ""
    import re

    tunnel_file = Path("data") / "tunnel_url.txt"
    if tunnel_file.exists():
        base = tunnel_file.read_text(encoding="utf-8", errors="ignore").strip().rstrip("/")
        if base.startswith("https://"):
            return f"{base}/app?key={settings.ingest_api_key}&uid={uid}"
    log_file = Path("data") / "tunnel.log"
    if log_file.exists():
        txt = log_file.read_text(encoding="utf-8", errors="ignore")
        matches = re.findall(r"https://[a-z0-9-]+\.trycloudflare\.com", txt)
        if matches:
            return f"{matches[-1]}/app?key={settings.ingest_api_key}&uid={uid}"
    return ""


def _bottom_reply_kb(user_id: int = 0) -> ReplyKeyboardMarkup:
    rows: List[List[Any]] = []
    mini_url = _get_mini_app_url(user_id) if user_id else ""
    if mini_url:
        rows.append([KeyboardButton("🚀 Tek Ekran Ofis Paneli (Mini App)", web_app=WebAppInfo(url=mini_url))])
    rows.extend(
        [
            ["➕ Portföy Ekle", "📋 Portföyler", "🏘 Mahalle FSBO"],
            ["🔍 İnceleme", "📸 Fotoğraf Görevleri", "🏠 Ana Menü"],
        ]
    )
    return ReplyKeyboardMarkup(
        rows,
        resize_keyboard=True,
        is_persistent=True,
    )


def _main_menu_keyboard(user_id: int = 0) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    mini_url = _get_mini_app_url(user_id) if user_id else ""
    if mini_url:
        rows.append([InlineKeyboardButton("🚀 Tek Ekran Ofis Paneli (Mini App)", web_app=WebAppInfo(url=mini_url))])
    rows.extend(
        [
            [
                InlineKeyboardButton("➕ Yeni Portföy Ekle", callback_data="menu:add_prop"),
                InlineKeyboardButton("📋 Portföyler", callback_data="menu:list_props:aktif"),
            ],
            [
                InlineKeyboardButton("🔍 Portföy Ara", callback_data="menu:search"),
                InlineKeyboardButton("👤 Müşteri Talebi Ekle", callback_data="menu:add_req"),
            ],
            [
                InlineKeyboardButton("🎯 Açık Talepler", callback_data="menu:list_reqs"),
                InlineKeyboardButton("📞 FSBO & Takip CRM", callback_data="menu:fsbo"),
            ],
            [
                InlineKeyboardButton("🔍 İncelenecek İlanlar", callback_data="menu:review"),
                InlineKeyboardButton("🤝 Satıcı Başvuruları", callback_data="menu:seller_leads"),
            ],
            [
                InlineKeyboardButton("📸 Fotoğraf Görevleri", callback_data="menu:photo_tasks"),
                InlineKeyboardButton("📊 Ofis Özeti", callback_data="menu:stats"),
            ],
        ]
    )
    if user_id and db.is_admin(user_id):
        rows.append(
            [
                InlineKeyboardButton("👥 Danışman Yönetimi", callback_data="menu:agents"),
                InlineKeyboardButton("🧹 Sohbeti Temizle", callback_data="menu:clear_chat"),
            ]
        )
    else:
        rows.append([InlineKeyboardButton("🧹 Sohbeti Temizle", callback_data="menu:clear_chat")])
    return InlineKeyboardMarkup(rows)


def _extract_nb_label(location_text: str) -> str:
    txt = (location_text or "").strip()
    if not txt:
        return "Diğer / Belirtilmemiş"
    parts = [p.strip() for p in txt.replace("-", "/").split("/") if p.strip()]
    tail = parts[-1] if parts else txt
    tail_compact = db._tr_norm(tail).replace(" ", "")
    full_compact = db._tr_norm(txt).replace(" ", "")

    # Sahibinden kısaltmaları (örn: G. Kemal Mah. -> Gazi Kemal)
    if "g.kemal" in tail_compact or "gkemal" in tail_compact or "g.kemal" in full_compact or "gkemal" in full_compact:
        return "Gazi Kemal"

    # Önce son parçada (mahalle kısmında) ara; Alipaşa semt ön ekini ezmek için Alipaşa dışı eşleşmelere öncelik ver
    non_alipasa = [nb for nb in KUTAHYA_MERKEZ_NEIGHBORHOODS if db._tr_norm(nb) != "alipasa"]
    for nb in non_alipasa:
        if db._tr_norm(nb).replace(" ", "") in tail_compact:
            return nb
    for nb in non_alipasa:
        if db._tr_norm(nb).replace(" ", "") in full_compact:
            return nb
    if "alipasa" in tail_compact or "alipasa" in full_compact:
        return "Alipaşa"
    return tail[:28] if tail else "Diğer / Belirtilmemiş"


async def _send_card_with_optional_photo(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    photo_url: str,
    caption: str,
    reply_markup: InlineKeyboardMarkup,
) -> None:
    if photo_url and photo_url.startswith("http"):
        try:
            sent = await context.bot.send_photo(
                chat_id=chat_id,
                photo=photo_url,
                caption=caption[:1020],
                reply_markup=reply_markup,
                parse_mode=ParseMode.HTML,
            )
            _track_msg(context, sent.message_id)
            return
        except Exception as exc:
            logger.debug("Harici fotoğraf gönderilemedi (%s), metin olarak gönderiliyor: %s", photo_url, exc)
    sent = await context.bot.send_message(
        chat_id=chat_id,
        text=caption,
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML,
    )
    _track_msg(context, sent.message_id)


def _nav_kb(
    kb: InlineKeyboardMarkup | None = None,
    show_back: bool = True,
    back_cb: str = "wiz:back",
    cancel_cb: str = "cancel",
) -> InlineKeyboardMarkup:
    rows = [list(r) for r in kb.inline_keyboard] if kb else []
    # Varolan tekli iptal satırını temizle ki tekrarlamasın
    if rows and len(rows[-1]) == 1 and rows[-1][0].callback_data == cancel_cb:
        rows.pop()
    nav_row: List[InlineKeyboardButton] = []
    if show_back:
        nav_row.append(InlineKeyboardButton("⬅️ Geri Dön", callback_data=back_cb))
    nav_row.append(InlineKeyboardButton("❌ İptal Et", callback_data=cancel_cb))
    rows.append(nav_row)
    return InlineKeyboardMarkup(rows)


def _wiz_reset(context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["wiz_hist"] = []


def _wiz_push(
    context: ContextTypes.DEFAULT_TYPE,
    state: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = ParseMode.HTML,
) -> None:
    hist: List[Dict[str, Any]] = context.user_data.setdefault("wiz_hist", [])
    hist.append(
        {
            "state": state,
            "text": text,
            "reply_markup": reply_markup,
            "parse_mode": parse_mode,
        }
    )


async def wiz_back(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if not query:
        return ConversationHandler.END
    await query.answer()
    hist: List[Dict[str, Any]] = context.user_data.get("wiz_hist") or []
    # Mevcut adımı atla, bir önceki adıma dön
    if len(hist) >= 2:
        hist.pop()
        prev = hist[-1]
        await _safe_edit_or_send(
            query,
            prev["text"],
            context=context,
            reply_markup=prev["reply_markup"],
            parse_mode=prev["parse_mode"],
        )
        return int(prev["state"])
    return await cancel_conv(update, context)


async def _safe_edit_or_send(
    query,
    text: str,
    context: ContextTypes.DEFAULT_TYPE | None = None,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str | None = ParseMode.HTML,
) -> None:
    msg = query.message
    if msg and (msg.photo or msg.video or msg.document):
        sent = await msg.reply_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
        if context is not None:
            _track_msg(context, sent.message_id)
    else:
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode=parse_mode)


def _property_actions_keyboard(prop_id: int, user_id: int = 0) -> InlineKeyboardMarkup:
    del_btn = (
        InlineKeyboardButton("🗑 Portföyü Sil (Admin)", callback_data=f"prop:del_confirm:{prop_id}")
        if (user_id and db.is_admin(user_id))
        else InlineKeyboardButton("🗑 Silme Talebi Gönder", callback_data=f"prop:del_req:{prop_id}")
    )
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📝 Sosyal Medya Metinleri", callback_data=f"prop:texts:{prop_id}"),
                InlineKeyboardButton("📣 Yayın Kuyruğuna Al", callback_data=f"prop:pub_menu:{prop_id}"),
            ],
            [
                InlineKeyboardButton("🎨 Tasarım Stüdyosu (Story/Post/Karusel)", callback_data=f"prop:images:{prop_id}"),
                InlineKeyboardButton("🎬 Reels Stüdyosu", callback_data=f"prop:reels:{prop_id}"),
            ],
            [
                InlineKeyboardButton("📥 Ham Arşivden Getir", callback_data=f"prop:get_raw:{prop_id}"),
                InlineKeyboardButton("✨ Hazır Arşivden Getir", callback_data=f"prop:get_proc:{prop_id}"),
            ],
            [
                InlineKeyboardButton("🖼 Medya Yönet (Ekle/Sil)", callback_data=f"prop:media_mgr:{prop_id}"),
                InlineKeyboardButton("✏️ Fiyat / Başlık", callback_data=f"prop:edit_menu:{prop_id}"),
            ],
            [
                InlineKeyboardButton("🎯 Eşleşen Müşteriler", callback_data=f"prop:matches:{prop_id}"),
                InlineKeyboardButton("🔄 Durum Değiştir", callback_data=f"prop:status_menu:{prop_id}"),
            ],
            [del_btn],
            [
                InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home"),
                InlineKeyboardButton("🧹 Sohbeti Temizle", callback_data="menu:clear_chat"),
            ],
        ]
    )


def _survey_keyboard(selected: List[str], prop_type: str = "Daire") -> InlineKeyboardMarkup:
    items = LAND_SURVEY_ITEMS if prop_type in LAND_TYPES else SURVEY_ITEMS
    rows: List[List[InlineKeyboardButton]] = []
    pair: List[InlineKeyboardButton] = []
    for key, label in items:
        prefix = "✅ " if key in selected else "⬜ "
        pair.append(InlineKeyboardButton(f"{prefix}{label}", callback_data=f"srv:toggle:{key}"))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([InlineKeyboardButton(f"➡️ Anketi Bitir ({len(selected)} seçili)", callback_data="srv:done")])
    rows.append([InlineKeyboardButton("❌ İptal Et", callback_data="cancel")])
    return InlineKeyboardMarkup(rows)


def _room_controls_keyboard(room_idx: int, total_rooms: int, total_saved: int) -> InlineKeyboardMarkup:
    row1 = []
    if room_idx + 1 < total_rooms:
        row1.append(InlineKeyboardButton("➡️ Sonraki Oda", callback_data="room:next"))
        row1.append(InlineKeyboardButton("⏭ Bu Odayı Geç", callback_data="room:skip"))
    rows = []
    if row1:
        rows.append(row1)
    rows.append(
        [InlineKeyboardButton(f"✅ Çekimi Bitir ve Kaydet ({total_saved} medya)", callback_data="media:done")]
    )
    rows.append(
        [
            InlineKeyboardButton("⬅️ Geri Dön", callback_data="wiz:back"),
            InlineKeyboardButton("❌ İptal Et", callback_data="cancel"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _reels_picker_keyboard(prop_id: int, photos: List[Dict[str, Any]], selected_ids: List[int]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    room_counts: Dict[str, int] = {}
    for ph in photos:
        rlabel = ph.get("room_label") or "Fotoğraf"
        room_counts[rlabel] = room_counts.get(rlabel, 0) + 1
        num = room_counts[rlabel]
        mid = int(ph["id"])
        if mid in selected_ids:
            order_no = selected_ids.index(mid) + 1
            btn_text = f"{order_no}️⃣ {rlabel} #{num} ✅"
        else:
            btn_text = f"⬜ {rlabel} #{num}"
        rows.append([InlineKeyboardButton(btn_text, callback_data=f"rpick:toggle:{prop_id}:{mid}")])

    action_row = []
    if selected_ids:
        action_row.append(
            InlineKeyboardButton(f"🎬 Seçilenlerle Reels Üret ({len(selected_ids)})", callback_data=f"rpick:go:{prop_id}")
        )
        action_row.append(InlineKeyboardButton("🧹 Sıfırla", callback_data=f"rpick:clear:{prop_id}"))
    if action_row:
        rows.append(action_row)
    rows.append([InlineKeyboardButton("⬅️ Reels Menüsüne Dön", callback_data=f"prop:reels:{prop_id}")])
    return InlineKeyboardMarkup(rows)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    if not _is_authorized(user.id):
        ag = db.get_agent(user.id)
        if ag and ag["status"] == "pending":
            msg = "⏳ Danışman kayıt talebiniz yönetici onayı bekliyor. Onaylandığında size bildirim gelecektir."
            kb = None
        elif ag and ag["status"] == "revoked":
            msg = "⛔ Ofis botu erişiminiz yönetici tarafından kapatılmıştır."
            kb = None
        else:
            msg = (
                f"🏢 <b>{settings.office_name} — Ofis Danışman Botu</b>\n\n"
                "Bu bot sadece onaylı ofis danışmanlarına açıktır.\n"
                "Ekibimizin bir parçasıysanız aşağıdaki butondan tek seferlik kayıt isteği gönderebilirsiniz:"
            )
            kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("📝 Danışman Kaydı Oluştur", callback_data="reg:start")]]
            )
        if update.message:
            await update.message.reply_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
        elif update.callback_query:
            await update.callback_query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
        return

    mini_url = _get_mini_app_url(user.id)
    if mini_url and update.effective_chat:
        try:
            await context.bot.set_chat_menu_button(
                chat_id=update.effective_chat.id,
                menu_button=MenuButtonWebApp(text="📱 Mini App", web_app=WebAppInfo(url=mini_url)),
            )
        except Exception:
            pass

    text = (
        f"🏢 <b>{settings.office_name} — Ofis Danışman Paneli</b>\n\n"
        "• Tüm ofis işlemlerinizi (FSBO, Portföyler, Talepler, Satıcılar, Bölge Öneri, Özet) tek ekranda yönetmek için <b>🚀 Tek Ekran Ofis Paneli (Mini App)</b> veya sol alttaki <b>📱 Mini App</b> butonunu kullanabilirsiniz.\n"
        "• Fotoğraf/Reels stüdyosu ve sohbet içi işlemler için aşağıdaki butonlar da aktiftir."
    )
    if update.message:
        await update.message.reply_text(
            "📌 Alt menü ve Mini App kısayolu sabitlendi.",
            reply_markup=_bottom_reply_kb(user.id),
        )
        await update.message.reply_text(
            text, reply_markup=_main_menu_keyboard(user.id), parse_mode=ParseMode.HTML
        )
    elif update.callback_query:
        await _safe_edit_or_send(
            update.callback_query,
            text,
            context=context,
            reply_markup=_main_menu_keyboard(user.id),
            parse_mode=ParseMode.HTML,
        )


async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user and update.message:
        await update.message.reply_text(
            f"Telegram Kullanıcı ID'niz: <code>{update.effective_user.id}</code>\n"
            "Bunu <code>.env</code> dosyasındaki <code>AGENT_IDS</code> alanına ekleyebilirsiniz.",
            parse_mode=ParseMode.HTML,
        )


async def cmd_publish_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user or not update.message:
        return
    if not _is_authorized(user.id):
        await update.message.reply_text("Bu komutu kullanma yetkiniz yok.")
        return
    st = db.get_publish_stats()
    plat_lines = "\n".join(
        f"• <b>{p.capitalize()}:</b> bekleyen {vals['pending']} | bugün {vals['sent_today']} | 24s hata {vals['failed_24h']}"
        for p, vals in st["by_platform"].items()
    )
    await update.message.reply_text(
        "📊 <b>Yayın Kuyruğu Özeti</b>\n\n"
        f"⏳ Bekleyen iş: <b>{st['pending']}</b>\n"
        f"✅ Bugün gönderilen: <b>{st['sent_today']}</b>\n"
        f"❌ Son 24s başarısız: <b>{st['failed_last_24h']}</b>\n"
        f"💬 WhatsApp bugün / kalan kota: <b>{st['whatsapp_today']}</b> / <b>{st['whatsapp_remaining']}</b> (günlük 50)\n\n"
        f"{plat_lines}",
        parse_mode=ParseMode.HTML,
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

    context.user_data["new_prop"] = {"city": settings.office_city, "created_by": user_id}
    context.user_data["survey_keys"] = []
    context.user_data["new_prop_media"] = []
    context.user_data["room_queue"] = []
    context.user_data["room_idx"] = 0

    _wiz_reset(context)
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🏷 Satılık", callback_data="lt:satilik"),
                InlineKeyboardButton("🔑 Kiralık", callback_data="lt:kiralik"),
            ],
            [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
        ]
    )
    msg = "➕ <b>Yeni Portföy & Saha Anketi</b>\n\n1/11 — İlan türünü seçin:"
    _wiz_push(context, P_LISTING_TYPE, msg, kb, ParseMode.HTML)
    if query:
        await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    elif update.message:
        await update.message.reply_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return P_LISTING_TYPE


async def add_prop_listing_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["new_prop"]["listing_type"] = query.data.split(":")[1]

    kb = _nav_kb(
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🏢 Daire", callback_data="pt:Daire"),
                    InlineKeyboardButton("🏡 Villa", callback_data="pt:Villa"),
                ],
                [
                    InlineKeyboardButton("🏗 Arsa", callback_data="pt:Arsa"),
                    InlineKeyboardButton("🌾 Tarla", callback_data="pt:Tarla"),
                ],
                [InlineKeyboardButton("🏪 İşyeri", callback_data="pt:İşyeri")],
            ]
        )
    )
    msg = "2/11 — Mülk tipini seçin:"
    _wiz_push(context, P_PROP_TYPE, msg, kb, ParseMode.HTML)
    await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return P_PROP_TYPE


def _city_keyboard() -> InlineKeyboardMarkup:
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
    return InlineKeyboardMarkup(rows)


def _district_keyboard(city: str) -> InlineKeyboardMarkup:
    districts = DISTRICTS_BY_CITY.get(city, [])
    rows: List[List[InlineKeyboardButton]] = []
    pair: List[InlineKeyboardButton] = []
    for idx, dist in enumerate(districts):
        label = f"📍 {dist} (Standart)" if (city == DEFAULT_CITY and dist == DEFAULT_DISTRICT) else dist
        pair.append(InlineKeyboardButton(label, callback_data=f"dist:idx:{idx}"))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([InlineKeyboardButton("✍️ Başka İlçe (Elle Yaz)", callback_data="dist:manual")])
    rows.append([InlineKeyboardButton("❌ İptal", callback_data="cancel")])
    return InlineKeyboardMarkup(rows)


def _neighborhood_keyboard(page: int = 0, per_page: int = 16) -> InlineKeyboardMarkup:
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
    return InlineKeyboardMarkup(rows)


def _rooms_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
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
    )


async def add_prop_type(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["new_prop"]["property_type"] = query.data.split(":")[1]
    await query.edit_message_text(
        "3/12 — <b>İl</b> seçin (veya doğrudan yazın):",
        reply_markup=_nav_kb(_city_keyboard()),
        parse_mode=ParseMode.HTML,
    )
    _wiz_push(context, P_CITY, "3/12 — <b>İl</b> seçin (veya doğrudan yazın):", _nav_kb(_city_keyboard()), ParseMode.HTML)
    return P_CITY


async def add_prop_city_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data

    if data == "city:quick_km":
        context.user_data["new_prop"]["city"] = DEFAULT_CITY
        context.user_data["new_prop"]["district"] = DEFAULT_DISTRICT
        await query.edit_message_text(
            "5/12 — <b>Kütahya / Merkez Mahalle</b> seçin (veya doğrudan yazın):",
            reply_markup=_neighborhood_keyboard(page=0),
            parse_mode=ParseMode.HTML,
        )
        return P_NEIGHBORHOOD

    if data == "city:manual":
        await query.edit_message_text(
            "3/12 — <b>İl</b> adını elle yazın:",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return P_CITY

    idx = int(data.split(":")[2])
    city = CITIES[idx] if 0 <= idx < len(CITIES) else DEFAULT_CITY
    context.user_data["new_prop"]["city"] = city
    await query.edit_message_text(
        f"4/12 — <b>{city}</b> için <b>İlçe</b> seçin (veya doğrudan yazın):",
        reply_markup=_district_keyboard(city),
        parse_mode=ParseMode.HTML,
    )
    return P_DISTRICT


async def add_prop_city_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    city = update.message.text.strip()
    context.user_data["new_prop"]["city"] = city
    if city in DISTRICTS_BY_CITY:
        await update.message.reply_text(
            f"4/12 — <b>{city}</b> için <b>İlçe</b> seçin (veya doğrudan yazın):",
            reply_markup=_district_keyboard(city),
            parse_mode=ParseMode.HTML,
        )
    else:
        await update.message.reply_text(
            f"4/12 — <b>{city}</b> için <b>İlçe</b> adını yazın:",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
    return P_DISTRICT


async def add_prop_district_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    city = context.user_data["new_prop"].get("city", DEFAULT_CITY)

    if data == "dist:manual":
        await query.edit_message_text(
            f"4/12 — <b>{city}</b> için <b>İlçe</b> adını elle yazın:",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return P_DISTRICT

    idx = int(data.split(":")[2])
    districts = DISTRICTS_BY_CITY.get(city, [])
    district = districts[idx] if 0 <= idx < len(districts) else DEFAULT_DISTRICT
    context.user_data["new_prop"]["district"] = district

    if city == DEFAULT_CITY and district == DEFAULT_DISTRICT:
        await query.edit_message_text(
            "5/12 — <b>Kütahya / Merkez Mahalle</b> seçin (veya doğrudan yazın):",
            reply_markup=_neighborhood_keyboard(page=0),
            parse_mode=ParseMode.HTML,
        )
    else:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("⏭ Geç", callback_data="nb:skip")],
                [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
            ]
        )
        await query.edit_message_text(
            f"5/12 — <b>{city} / {district}</b> için <b>Mahalle / Semt</b> yazın:",
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
    return P_NEIGHBORHOOD


async def add_prop_district_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    district = update.message.text.strip()
    city = context.user_data["new_prop"].get("city", DEFAULT_CITY)
    context.user_data["new_prop"]["district"] = district

    if city == DEFAULT_CITY and district.lower() == DEFAULT_DISTRICT.lower():
        context.user_data["new_prop"]["district"] = DEFAULT_DISTRICT
        await update.message.reply_text(
            "5/12 — <b>Kütahya / Merkez Mahalle</b> seçin (veya doğrudan yazın):",
            reply_markup=_neighborhood_keyboard(page=0),
            parse_mode=ParseMode.HTML,
        )
    else:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("⏭ Geç", callback_data="nb:skip")],
                [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
            ]
        )
        await update.message.reply_text(
            f"5/12 — <b>{city} / {district}</b> için <b>Mahalle / Semt</b> yazın:",
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
    return P_NEIGHBORHOOD


async def add_prop_neighborhood_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data

    if data.startswith("nb:page:"):
        page = int(data.split(":")[2])
        await query.edit_message_reply_markup(reply_markup=_neighborhood_keyboard(page=page))
        return P_NEIGHBORHOOD

    if data == "nb:manual":
        await query.edit_message_text(
            "5/12 — <b>Mahalle / Semt</b> adını elle yazın (geçmek için <code>-</code>):",
            reply_markup=_cancel_kb(),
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
            "6/12 — <b>Arsa / Tarla Alanı (m²)</b> yazın (örn: 500, 3500):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return P_AREA

    await query.edit_message_text(
        "6/12 — <b>Oda sayısını</b> seçin (veya elle yazın, örn: 3+2):",
        reply_markup=_rooms_keyboard(),
        parse_mode=ParseMode.HTML,
    )
    return P_ROOMS


async def add_prop_neighborhood_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    context.user_data["new_prop"]["neighborhood"] = "" if val == "-" else val
    if context.user_data["new_prop"].get("property_type") in LAND_TYPES:
        context.user_data["new_prop"]["rooms"] = ""
        context.user_data["new_prop"]["floor"] = ""
        await update.message.reply_text(
            "6/12 — <b>Arsa / Tarla Alanı (m²)</b> yazın (örn: 500, 3500):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return P_AREA

    await update.message.reply_text(
        "6/12 — <b>Oda sayısını</b> seçin (veya elle yazın, örn: 3+2):",
        reply_markup=_rooms_keyboard(),
        parse_mode=ParseMode.HTML,
    )
    return P_ROOMS


async def add_prop_rooms_cb(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    val = query.data.split(":")[1]
    context.user_data["new_prop"]["rooms"] = "" if val == "-" else val
    await query.edit_message_text(
        "6/11 — <b>Brüt / Net Metrekare (m²)</b> yazın (örn: <code>145/120</code> veya sadece <code>145</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return P_AREA


async def add_prop_rooms_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    context.user_data["new_prop"]["rooms"] = "" if val == "-" else val
    await update.message.reply_text(
        "6/11 — <b>Brüt / Net Metrekare (m²)</b> yazın (örn: <code>145/120</code> veya sadece <code>145</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return P_AREA


async def add_prop_area(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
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
            "8/12 — <b>Fiyat (TL)</b> yazın (örn: 2500000 veya 2.5m):",
            reply_markup=_cancel_kb(),
            parse_mode=ParseMode.HTML,
        )
        return P_PRICE
    await update.message.reply_text(
        "7/12 — <b>Kat bilgisi</b> yazın (örn: 4. Kat, Bahçe Katı; geçmek için <code>-</code>):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return P_FLOOR


async def add_prop_floor(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    context.user_data["new_prop"]["floor"] = "" if val == "-" else val
    await update.message.reply_text(
        "8/11 — <b>Fiyat (TL)</b> yazın (örn: 8500000 veya 8.5m veya 45bin):",
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return P_PRICE


async def add_prop_price(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    price = parse_price(update.message.text)
    if price <= 0:
        await update.message.reply_text(
            "⚠️ Geçerli bir fiyat yazın (örn: 8500000 veya 8.5m):",
            reply_markup=_cancel_kb(),
        )
        return P_PRICE
    context.user_data["new_prop"]["price"] = price

    selected = context.user_data.get("survey_keys", [])
    prop_type = context.user_data["new_prop"].get("property_type", "Daire")
    if prop_type in LAND_TYPES:
        prompt_text = (
            f"9/12 — <b>{prop_type} Özellik & İmar Anketi</b>\n\n"
            "Tapu, imar, cephe ve altyapı özelliklerini işaretleyin:"
        )
    else:
        prompt_text = (
            "9/12 — <b>Daire Özellik & Bölüm Anketi</b>\n\n"
            "Mülkte bulunan bölümleri ve özellikleri işaretleyin.\n"
            "<i>(Kiler, Alaturka WC, Ebeveyn Banyosu, Balkon gibi seçimleriniz birazdan oda fotoğraf çekim listesini otomatik oluşturacak!)</i>"
        )
    await update.message.reply_text(
        prompt_text,
        reply_markup=_survey_keyboard(selected, prop_type=prop_type),
        parse_mode=ParseMode.HTML,
    )
    return P_SURVEY


async def add_prop_survey_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    key = query.data.split(":")[2]
    selected: List[str] = context.user_data.setdefault("survey_keys", [])
    if key in selected:
        selected.remove(key)
    else:
        selected.append(key)
    prop_type = context.user_data.get("new_prop", {}).get("property_type", "Daire")
    await query.edit_message_reply_markup(reply_markup=_survey_keyboard(selected, prop_type=prop_type))
    return P_SURVEY


async def add_prop_survey_done(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    selected: List[str] = context.user_data.get("survey_keys", [])
    labels = [SURVEY_LABEL_MAP[k] for k in selected if k in SURVEY_LABEL_MAP]
    context.user_data["new_prop"]["features"] = ", ".join(labels)

    p = context.user_data["new_prop"]
    auto_parts = [p.get("district", ""), p.get("neighborhood", ""), p.get("rooms", ""), p.get("property_type", "")]
    auto_title = " ".join(x for x in auto_parts if x).strip() or "Yeni Portföy"
    context.user_data["auto_title"] = auto_title

    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(f"✨ Otomatik Kullan: {auto_title}", callback_data="title:auto")],
            [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
        ]
    )
    await query.edit_message_text(
        "10/11 — <b>İlan başlığını</b> yazın veya aşağıdaki otomatik başlığı seçin:",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return P_TITLE


def _owner_prompt_text(new_prop: Dict[str, Any]) -> str:
    base = (
        "11/11 — <b>Mal sahibi bilgisi ve gizli ofis notu</b> (müşterilerle ASLA paylaşılmaz)\n"
        "(örn: Mehmet Bey 0532..., anahtar ofiste; geçmek için <code>-</code>):"
    )
    owner_name = new_prop.get("owner_name", "")
    owner_phone = new_prop.get("owner_phone", "")
    if owner_name or owner_phone:
        prefill = " - ".join(x for x in [owner_name, owner_phone] if x)
        return (
            f"11/11 — <b>Mal sahibi bilgisi ve gizli ofis notu</b> (müşterilerle ASLA paylaşılmaz)\n"
            f"<i>Kayıttan aktarılan: <b>{prefill}</b></i>\n"
            "Ek not yazabilir veya mevcut bilgiyi korumak için <code>-</code> gönderebilirsiniz:"
        )
    return base


async def add_prop_title_auto(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["new_prop"]["title"] = context.user_data.get("auto_title", "Yeni Portföy")
    await query.edit_message_text(
        _owner_prompt_text(context.user_data["new_prop"]),
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return P_OWNER


async def add_prop_title_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["new_prop"]["title"] = update.message.text.strip()
    await update.message.reply_text(
        _owner_prompt_text(context.user_data["new_prop"]),
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return P_OWNER


async def _send_room_prompt(target_msg, context: ContextTypes.DEFAULT_TYPE) -> None:
    queue: List[str] = context.user_data["room_queue"]
    idx: int = context.user_data["room_idx"]
    saved_count = len([m for m in context.user_data.get("new_prop_media", []) if not m.get("deleted")])
    room_name = queue[idx]
    text = (
        f"📸 <b>ODA ÇEKİMİ ({idx + 1}/{len(queue)}): {room_name.upper()}</b>\n\n"
        f"Şimdi <b>{room_name}</b> fotoğraf(lar)ını çekip gönderin (isterseniz video da atabilirsiniz).\n"
        "Beğenmediğiniz kareyi fotoğrafın altındaki <b>🗑 Ele</b> butonuyla anında silebilirsiniz."
    )
    await target_msg.reply_text(
        text,
        reply_markup=_room_controls_keyboard(idx, len(queue), saved_count),
        parse_mode=ParseMode.HTML,
    )


async def add_prop_owner(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    val = update.message.text.strip()
    if val != "-":
        context.user_data["new_prop"]["owner_notes"] = val

    prop = context.user_data["new_prop"]
    survey_keys = context.user_data.get("survey_keys", [])
    queue = _build_room_queue(prop.get("property_type", "Daire"), prop.get("rooms", ""), survey_keys)
    context.user_data["room_queue"] = queue
    context.user_data["room_idx"] = 0
    context.user_data["upload_mode"] = "batch"

    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📸 Oda Oda Çek (Saha Modu)", callback_data="mode:room")],
            [InlineKeyboardButton("📂 Toplu / Manuel Yükle (Galeri)", callback_data="mode:batch")],
            [InlineKeyboardButton("⏭ Şimdilik Medyasız Kaydet", callback_data="media:done")],
            [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
        ]
    )
    await update.message.reply_text(
        "📸 <b>Fotoğraf / Video Yükleme Şeklini Seçin:</b>\n\n"
        "• <b>Oda Oda Çek:</b> Anketinize göre sırayla her odayı ister.\n"
        "• <b>Toplu / Manuel Yükle:</b> Mal sahibinden veya başka ofisten gelen tüm fotoğraf/videoları tek seferde atarsınız (sonradan oda etiketi ekleyebilir veya silebilirsiniz).",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return P_MEDIA


async def add_prop_choose_mode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    mode = query.data.split(":")[1]
    context.user_data["upload_mode"] = mode

    if mode == "room":
        queue = context.user_data.get("room_queue", ["Genel"])
        await query.edit_message_text(
            f"📋 Anketinize göre çekim listesi hazırlandı ({len(queue)} bölüm):\n"
            + " → ".join(queue)
        )
        await _send_room_prompt(query.message, context)
    else:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Yüklemeyi Bitir ve Kaydet", callback_data="media:done")],
                [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
            ]
        )
        await query.edit_message_text(
            "📂 <b>Toplu / Manuel Yükleme Modu</b>\n\n"
            "Galerinizden veya mal sahibinden gelen tüm fotoğraf/videoları şimdi peş peşe gönderin.\n"
            "İsterseniz gelen her karenin altından <b>⭐ Kapak Yap</b> veya <b>🗑 Ele</b> diyebilirsiniz. Bitince alttaki butona basın:",
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
    return P_MEDIA


async def add_prop_receive_media(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    media_list: List[Dict[str, Any]] = context.user_data.setdefault("new_prop_media", [])
    upload_mode = context.user_data.get("upload_mode", "batch")
    queue: List[str] = context.user_data.get("room_queue", ["Genel"])
    idx: int = context.user_data.get("room_idx", 0)
    room_name = queue[idx] if (upload_mode == "room" and idx < len(queue)) else "Genel"

    item_idx = len(media_list)
    if update.message.photo:
        photo = update.message.photo[-1]
        media_list.append(
            {"type": "photo", "file_id": photo.file_id, "room": room_name, "is_cover": False, "deleted": False}
        )
    elif update.message.video:
        video = update.message.video
        media_list.append(
            {"type": "video", "file_id": video.file_id, "room": room_name, "is_cover": False, "deleted": False}
        )
    else:
        return P_MEDIA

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
        f"✅ <b>{room_name}</b> medyası eklendi (#{active_count}).",
        reply_to_message_id=update.message.message_id,
        reply_markup=InlineKeyboardMarkup(rows),
        parse_mode=ParseMode.HTML,
    )
    _track_msg(context, sent_shot.message_id)
    return P_MEDIA


async def add_prop_shot_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    _, action, idx_str = query.data.split(":")
    item_idx = int(idx_str)
    media_list: List[Dict[str, Any]] = context.user_data.get("new_prop_media", [])
    upload_mode = context.user_data.get("upload_mode", "batch")
    queue: List[str] = context.user_data.get("room_queue", ["Genel"])
    idx: int = context.user_data.get("room_idx", 0)

    if item_idx >= len(media_list):
        await query.answer("Kare bulunamadı.")
        return P_MEDIA

    if action == "del":
        media_list[item_idx]["deleted"] = True
        media_list[item_idx]["is_cover"] = False
        active_count = len([m for m in media_list if not m["deleted"]])
        del_rows = []
        if upload_mode == "room" and idx + 1 < len(queue):
            del_rows.append([InlineKeyboardButton("➡️ Sonraki Oda", callback_data="room:next")])
        del_rows.append([InlineKeyboardButton(f"✅ Bitir ve Kaydet ({active_count})", callback_data="media:done")])
        await query.answer("Kare elendi!")
        await query.edit_message_text(
            f"🗑 <s>{media_list[item_idx]['room']} karesi elendi</s>",
            reply_markup=InlineKeyboardMarkup(del_rows),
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
        await query.answer("Kapak fotoğrafı olarak seçildi!")
        await query.edit_message_text(
            f"⭐ <b>{media_list[item_idx]['room']}</b> karesi <b>Kapak Fotoğrafı</b> seçildi!",
            reply_markup=InlineKeyboardMarkup(cov_rows),
            parse_mode=ParseMode.HTML,
        )
    return P_MEDIA


async def add_prop_room_nav(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    queue: List[str] = context.user_data.get("room_queue", [])
    idx: int = context.user_data.get("room_idx", 0)

    if idx + 1 < len(queue):
        context.user_data["room_idx"] = idx + 1
        await _send_room_prompt(query.message, context)
    else:
        saved_count = len([m for m in context.user_data.get("new_prop_media", []) if not m.get("deleted")])
        await query.message.reply_text(
            "🎉 Tüm odalar tamamlandı! Kaydetmek için aşağıdaki butona basın:",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton(f"✅ Kaydet ({saved_count} medya)", callback_data="media:done")]]
            ),
        )
    return P_MEDIA


async def add_prop_finish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer("Portföy kaydediliyor...")

    prop_data = context.user_data.get("new_prop", {})
    raw_media: List[Dict[str, Any]] = context.user_data.get("new_prop_media", [])
    kept_media = [m for m in raw_media if not m.get("deleted")]

    prop = db.add_property(prop_data)

    archived_raw_count = 0
    for item in kept_media:
        mid = db.add_media(
            prop["id"],
            item["type"],
            file_path="",
            telegram_file_id=item["file_id"],
            room_label=item.get("room", ""),
            is_cover=1 if item.get("is_cover") else 0,
        )
        if await archive_raw_media(
            context.bot,
            prop,
            mid,
            item["type"],
            telegram_file_id=item["file_id"],
            room_label=item.get("room", ""),
        ):
            archived_raw_count += 1

    has_photos = any(m["type"] == "photo" for m in kept_media)
    if not has_photos and prop.get("status", "aktif") not in ("pasif", "satildi"):
        owner_uid = int(prop.get("created_by") or query.from_user.id)
        db.ensure_photo_task(prop["id"], prop["code"], prop["title"], owner_uid)

    matches = db.find_matching_requests(prop)
    notified_customers = await notify_matching_customers(prop, matches)

    summary = (
        f"✅ <b>Portföy Kaydedildi!</b>\n\n"
        f"{format_property_card(prop, include_owner=True)}\n\n"
        f"📸 Kaydedilen medya: <b>{len(kept_media)}</b> (Elenen: {len(raw_media) - len(kept_media)})\n"
        f"🎯 Eşleşen müşteri talebi: <b>{len(matches)}</b>"
    )
    if not has_photos:
        summary += "\n📌 <b>Görev Oluşturuldu:</b> Bu portföyün fotoğrafı eklenecek."
    if archived_raw_count:
        summary += f"\n📥 Ham Arşiv Kanalına yedeklenen: <b>{archived_raw_count}</b>"
    if notified_customers:
        summary += f" (🔔 {notified_customers} Müşteri Botu abonesine anında bildirim gitti!)"

    await query.edit_message_text(
        summary,
        reply_markup=_property_actions_keyboard(prop["id"], query.from_user.id),
        parse_mode=ParseMode.HTML,
    )
    for k in ("new_prop", "new_prop_media", "survey_keys", "room_queue", "room_idx", "auto_title"):
        context.user_data.pop(k, None)
    return ConversationHandler.END


# -------------------- ÖZEL REELS MEDYA YÜKLEME --------------------

async def custom_reels_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    prop_id = int(query.data.split(":")[2])
    context.user_data["custom_reels_prop_id"] = prop_id
    context.user_data["custom_reels_items"] = []

    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🎬 Gönderdiklerimle Reels Üret", callback_data="creels:go")],
            [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
        ]
    )
    await query.edit_message_text(
        "📹 <b>Özel Reels Üretimi</b>\n\n"
        "Portföy fotoğraflarından bağımsız olarak, sadece bu Reels videosunda kullanmak istediğiniz "
        "<b>fotoğrafları (istediğiniz sırayla)</b> veya <b>1 adet ham videoyu</b> şimdi gönderin.\n\n"
        "Bitince aşağıdaki butona basın:",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return CUSTOM_REELS_MEDIA


async def custom_reels_receive(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    items: List[Dict[str, str]] = context.user_data.setdefault("custom_reels_items", [])
    if update.message.photo:
        items.append({"type": "photo", "file_id": update.message.photo[-1].file_id})
    elif update.message.video:
        items.append({"type": "video", "file_id": update.message.video.file_id})
    else:
        return CUSTOM_REELS_MEDIA

    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(f"🎬 Reels Üret ({len(items)} medya)", callback_data="creels:go")],
            [InlineKeyboardButton("❌ İptal", callback_data="cancel")],
        ]
    )
    await update.message.reply_text(
        f"📥 Reels medyası alındı ({len(items)}). Sırayla eklemeye devam edebilir veya üretebilirsiniz:",
        reply_markup=kb,
    )
    return CUSTOM_REELS_MEDIA


async def custom_reels_go(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    prop_id = context.user_data.pop("custom_reels_prop_id", 0)
    items: List[Dict[str, str]] = context.user_data.pop("custom_reels_items", [])
    prop = db.get_property(prop_id)

    if not prop or not items:
        await query.edit_message_text("⚠️ En az 1 fotoğraf veya video göndermelisiniz.", reply_markup=_main_menu_keyboard())
        return ConversationHandler.END

    status_msg = await query.edit_message_text("🎬 Özel Reels videosu hazırlanıyor... (10-25 saniye sürebilir)")
    tmp_dir = Path(tempfile.mkdtemp(prefix="creels_in_"))
    out_video = None
    try:
        photos: List[Path] = []
        video_path = None
        for idx, it in enumerate(items):
            tg_file = await context.bot.get_file(it["file_id"])
            ext = ".mp4" if it["type"] == "video" else ".jpg"
            dest = tmp_dir / f"in_{idx:02d}{ext}"
            await tg_file.download_to_drive(custom_path=str(dest))
            if it["type"] == "video" and video_path is None:
                video_path = dest
            elif it["type"] == "photo":
                photos.append(dest)

        reels_theme = context.user_data.get("reels_theme", DEFAULT_THEME)
        if video_path:
            out_video = await asyncio.to_thread(generate_reels_from_video, prop, video_path, theme=reels_theme)
        else:
            out_video = await asyncio.to_thread(generate_reels_from_photos, prop, photos, theme=reels_theme)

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
    prop_id = int(query.data.split(":")[2])
    context.user_data["add_more_prop_id"] = prop_id
    context.user_data["add_more_count"] = 0
    kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("✅ Yüklemeyi Bitir", callback_data=f"mm:add_done:{prop_id}")]]
    )
    await query.edit_message_text(
        "➕ <b>Portföye Yeni Medya Ekle</b>\n\n"
        "Eklemek istediğiniz fotoğraf veya videoları şimdi peş peşe gönderin.\n"
        "Bitince aşağıdaki butona basın:",
        reply_markup=kb,
        parse_mode=ParseMode.HTML,
    )
    return ADD_MORE_MEDIA


async def add_more_media_receive(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    prop_id = context.user_data.get("add_more_prop_id", 0)
    prop = db.get_property(prop_id)
    if not prop:
        return ConversationHandler.END

    if update.message.photo:
        file_id = update.message.photo[-1].file_id
        mtype = "photo"
    elif update.message.video:
        file_id = update.message.video.file_id
        mtype = "video"
    else:
        return ADD_MORE_MEDIA

    mid = db.add_media(prop_id, mtype, file_path="", telegram_file_id=file_id, room_label="Genel")
    await archive_raw_media(context.bot, prop, mid, mtype, telegram_file_id=file_id, room_label="Genel")

    cnt = context.user_data.get("add_more_count", 0) + 1
    context.user_data["add_more_count"] = cnt
    kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton(f"✅ Yüklemeyi Bitir ({cnt} yeni eklendi)", callback_data=f"mm:add_done:{prop_id}")]]
    )
    await update.message.reply_text(f"📥 Kaydedildi ({cnt} yeni medya). Devam edebilir veya bitirebilirsiniz:", reply_markup=kb)
    return ADD_MORE_MEDIA


async def add_more_media_done(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    prop_id = int(query.data.split(":")[2])
    context.user_data.pop("add_more_prop_id", None)
    cnt = context.user_data.pop("add_more_count", 0)
    prop = db.get_property(prop_id)
    if prop:
        await query.edit_message_text(
            f"✅ <b>{cnt} yeni medya</b> portföye eklendi!\n\n{format_property_card(prop, include_owner=True)}",
            reply_markup=_property_actions_keyboard(prop_id, query.from_user.id),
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
    elif lead_kind == "rev":
        lead = db.get_review_listing(lead_id)
        if not lead:
            await query.edit_message_text("İlan kaydı bulunamadı.", reply_markup=_main_menu_keyboard(user_id))
            return ConversationHandler.END
        new_prop["portal_url"] = lead.get("url", "")
        if lead.get("advertiser_name"):
            new_prop["owner_name"] = lead["advertiser_name"]
        if lead.get("advertiser_phone"):
            new_prop["owner_phone"] = lead["advertiser_phone"]
        notes_parts = [f"İnceleme #{lead_id}"]
        if lead.get("title"):
            notes_parts.append(lead["title"])
        if lead.get("price"):
            notes_parts.append(f"İlan fiyatı: {format_price(lead['price'])}")
        if lead.get("specs_text"):
            notes_parts.append(lead["specs_text"])
        new_prop["owner_notes"] = " | ".join(notes_parts)
        summary_lines.append(f"📌 {lead.get('title', '-')}")
        if lead.get("price"):
            summary_lines.append(f"💰 {format_price(lead['price'])}")
        if lead.get("location_text"):
            summary_lines.append(f"📍 {lead['location_text']}")
        src_title = f"İncelenecek İlan #{lead_id}"
        db.update_review_listing_status(lead_id, "portfoy_oldu", assigned_to=user_id)
    else:
        lead = db.get_fsbo_lead(lead_id)
        if not lead:
            await query.edit_message_text("FSBO kaydı bulunamadı.", reply_markup=_main_menu_keyboard(user_id))
            return ConversationHandler.END
        new_prop["owner_name"] = lead.get("owner_name", "")
        new_prop["owner_phone"] = lead.get("phone", "")
        notes_parts = [f"FSBO #{lead_id}"]
        if lead.get("notes"):
            notes_parts.append(lead["notes"])
        if lead.get("price"):
            notes_parts.append(f"İlk ilan fiyatı: {format_price(lead['price'])}")
        new_prop["owner_notes"] = " | ".join(notes_parts)
        if lead.get("listing_url"):
            new_prop["portal_url"] = lead["listing_url"]
        summary_lines.append(f"👤 {lead.get('owner_name', '-')} ({lead.get('phone') or '-'})")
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

    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🏷 Satılık", callback_data="lt:satilik"),
                InlineKeyboardButton("🔑 Kiralık", callback_data="lt:kiralik"),
            ],
            [InlineKeyboardButton("❌ İptal Et", callback_data="cancel")],
        ]
    )
    msg = (
        f"➕ <b>{src_title} → Portföye Çevir</b>\n\n"
        f"<i>Ön doldurulan bilgiler:</i>\n" + "\n".join(summary_lines) + "\n\n"
        "1/11 — İlan türünü seçin:"
    )
    await query.edit_message_text(msg, reply_markup=kb, parse_mode=ParseMode.HTML)
    return P_LISTING_TYPE


async def edit_prop_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    _, field, prop_id_s = query.data.split(":")
    context.user_data["edit_prop_id"] = int(prop_id_s)
    context.user_data["edit_prop_field"] = field
    prompts = {
        "price": "💰 Yeni <b>fiyatı (TL)</b> yazın (örn: 9250000 veya 9.25m):",
        "title": "📌 Yeni <b>ilan başlığını</b> yazın:",
        "features": "✨ Yeni <b>özellikleri</b> yazın (örn: Asansörlü, Kapalı Otopark, Balkonlu; temizlemek için <code>-</code>):",
        "description": "📝 Yeni <b>ilan açıklamasını</b> yazın (temizlemek için <code>-</code>):",
        "owner_notes": "🔒 Yeni <b>mal sahibi / gizli ofis notunu</b> yazın (müşterilere gizlidir; temizlemek için <code>-</code>):",
        "eids_code": "🛡 <b>EİDS / Doğrulanmış İlan Numarasını</b> yazın (temizlemek için <code>-</code>):",
        "portal_url": "🔗 <b>Doğrulanmış İlan Linkini</b> yapıştırın (Sahibinden / Hepsiemlak vb., temizlemek için <code>-</code>):",
        "location": (
            "📍 Telegram'daki <b>📎 (Ataş) → Konum</b> menüsünden portföyün konumunu paylaşın.\n"
            "<i>(Müşterilere gizlidir, sadece ofis panelinde Google Haritalar linki olarak görünür. Temizlemek için <code>-</code> yazın.)</i>"
        ),
    }
    await query.edit_message_text(
        prompts.get(field, "Yeni değeri yazın:"),
        reply_markup=_cancel_kb(),
        parse_mode=ParseMode.HTML,
    )
    return EDIT_PROP_VALUE


async def edit_prop_location(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if context.user_data.get("edit_prop_field") != "location" or not update.message or not update.message.location:
        return EDIT_PROP_VALUE
    prop_id = context.user_data.pop("edit_prop_id", 0)
    context.user_data.pop("edit_prop_field", None)
    loc = update.message.location
    db.update_property_location(prop_id, loc.latitude, loc.longitude)
    prop = db.get_property(prop_id)
    if prop:
        await update.message.reply_text(
            f"✅ Konum kaydedildi!\n\n{format_property_card(prop, include_owner=True)}",
            reply_markup=_property_actions_keyboard(prop_id, update.effective_user.id if update.effective_user else 0),
            parse_mode=ParseMode.HTML,
        )
    return ConversationHandler.END


async def edit_prop_save(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    prop_id = context.user_data.pop("edit_prop_id", 0)
    field = context.user_data.pop("edit_prop_field", "")
    raw = update.message.text.strip()

    if field == "location":
        if raw == "-":
            db.update_property_location(prop_id, 0.0, 0.0)
            prop = db.get_property(prop_id)
            if prop:
                await update.message.reply_text(
                    f"✅ Konum temizlendi!\n\n{format_property_card(prop, include_owner=True)}",
                    reply_markup=_property_actions_keyboard(prop_id, update.effective_user.id if update.effective_user else 0),
                    parse_mode=ParseMode.HTML,
                )
            return ConversationHandler.END
        context.user_data["edit_prop_id"] = prop_id
        context.user_data["edit_prop_field"] = field
        await update.message.reply_text(
            "⚠️ Lütfen Telegram'dan <b>Konum (📎 → Konum)</b> paylaşın veya temizlemek için <code>-</code> yazın:",
            reply_markup=_cancel_kb(),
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
                "⚠️ Geçerli bir fiyat yazın (örn: 9250000 veya 9.25m):",
                reply_markup=_cancel_kb(),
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
        prefix = "✅ Güncellendi!"
        if field == "price" and old_price > 0 and val < old_price:
            matches = db.find_matching_requests(prop)
            sent_cust = await notify_price_drop_customers(prop, old_price, matches)
            prefix = (
                f"📉 <b>Fiyat düştü!</b> (<s>{format_price(old_price)}</s> → <b>{format_price(val)}</b>)\n"
                f"🎯 Eşleşen talep: <b>{len(matches)}</b> | 📣 Müşteri botundan <b>{sent_cust}</b> aboneye fırsat bildirimi gönderildi!"
            )
        await update.message.reply_text(
            f"{prefix}\n\n{format_property_card(prop, include_owner=True)}",
            reply_markup=_property_actions_keyboard(prop_id, update.effective_user.id if update.effective_user else 0),
            parse_mode=ParseMode.HTML,
        )
    return ConversationHandler.END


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
        context.user_data["new_fsbo"]["listing_url"] = val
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


async def cancel_conv(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    kb = _main_menu_keyboard(uid) if _is_authorized(uid) else None
    if update.callback_query:
        await update.callback_query.answer("İptal edildi.")
        await update.callback_query.edit_message_text("İşlem iptal edildi.", reply_markup=kb)
    elif update.message:
        await update.message.reply_text("İşlem iptal edildi.", reply_markup=kb)
    return ConversationHandler.END


# -------------------- BUTON AKSİYONLARI --------------------

async def handle_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not _is_authorized(query.from_user.id):
        return
    await query.answer()
    data = query.data

    if data == "menu:home":
        await cmd_start(update, context)
        return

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
        return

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
                        f"{p['code']} | {listing_label(p['listing_type'])} | {p['district']} {p['rooms'] or p['property_type']} | {format_price(p['price'])}",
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
        return

    if data == "menu:list_reqs":
        reqs = db.list_client_requests(limit=20)
        if not reqs:
            await query.edit_message_text("🎯 Henüz aktif müşteri talebi yok.", reply_markup=_main_menu_keyboard(query.from_user.id))
            return
        buttons = []
        for r in reqs:
            budget = format_price(r["max_price"]) if r["max_price"] else "Sınırsız"
            ptype = r.get("property_type") or ""
            buttons.append(
                [
                    InlineKeyboardButton(
                        f"👤 {r['client_name']} | {listing_label(r['listing_type'])} {ptype} | {r['district'] or 'Genel'} | {budget}",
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
        return

    if data.startswith("req:view:"):
        req_id = int(data.split(":")[2])
        r = db.get_client_request(req_id)
        if not r or not r.get("active"):
            await query.edit_message_text("Bu talep bulunamadı veya kapatılmış.", reply_markup=_main_menu_keyboard(query.from_user.id))
            return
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
        return

    if data.startswith("req:matches:"):
        req_id = int(data.split(":")[2])
        r = db.get_client_request(req_id)
        if not r:
            return
        props = db.find_matching_properties(r)
        if not props:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="🏠 Şu an bu talebe uyan aktif portföy bulunamadı.",
            )
            return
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
        return

    if data.startswith("req:close:"):
        req_id = int(data.split(":")[2])
        r = db.get_client_request(req_id)
        uid = query.from_user.id
        if not r:
            return
        if not (db.is_admin(uid) or (r.get("created_by") and int(r["created_by"]) == uid)):
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="⛔ Bu talebi sadece kaydeden danışman veya yönetici kapatabilir.",
            )
            return
        db.close_client_request(req_id)
        await query.edit_message_text(
            f"✅ <b>{r['client_name']}</b> talebi kapatıldı.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Açık Talepler", callback_data="menu:list_reqs")]]),
            parse_mode=ParseMode.HTML,
        )
        return

    # -------------------- SATICI / KİRALAYAN BAŞVURULARI --------------------
    if data == "menu:seller_leads":
        leads = db.list_seller_leads(only_open=True, limit=20)
        if not leads:
            await query.edit_message_text(
                "🤝 Şu an açık satıcı/kiralayan başvurusu yok.",
                reply_markup=_main_menu_keyboard(query.from_user.id),
            )
            return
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
        return

    if data.startswith("slead:view:"):
        lead_id = int(data.split(":")[2])
        l = db.get_seller_lead(lead_id)
        if not l:
            return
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
        return

    if data.startswith("slead:close:"):
        lead_id = int(data.split(":")[2])
        db.update_seller_lead_status(lead_id, "kapali")
        await query.edit_message_text(
            "✅ Başvuru kapatıldı.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Başvurular", callback_data="menu:seller_leads")]]),
        )
        return

    # -------------------- İNCELEME KANALI BUTONLARI (chrev:) --------------------
    if data.startswith("chrev:"):
        _, action, rev_id_s = data.split(":")
        rev_id = int(rev_id_s)
        it = db.get_review_listing(rev_id)
        if not it:
            return
        uid = query.from_user.id
        ag = db.get_agent(uid)
        agent_name = ag["full_name"] if ag else (query.from_user.full_name or str(uid))

        async def _edit_channel_post(badge: str, reply_kb: InlineKeyboardMarkup | None = None) -> None:
            new_cap = build_review_channel_caption(db.get_review_listing(rev_id) or it, badge_line=badge)
            try:
                if query.message and query.message.photo:
                    await query.edit_message_caption(caption=new_cap[:1020], reply_markup=reply_kb, parse_mode=ParseMode.HTML)
                else:
                    await query.edit_message_text(text=new_cap, reply_markup=reply_kb, parse_mode=ParseMode.HTML)
            except Exception as exc:
                logger.debug("Kanal mesajı güncellenemedi: %s", exc)

        if action == "skip":
            db.update_review_listing_status(rev_id, "uygun_degil", assigned_to=uid)
            await _edit_channel_post(f"⏭ <b>Pas Geçildi</b> ({agent_name})")
            return

        if action == "agency":
            db.upsert_review_listing({**it, "seller_type": "Emlak Ofisi / Firma"})
            db.update_review_listing_status(rev_id, "emlak_ofisi", assigned_to=uid)
            await _edit_channel_post(f"🏢 <b>Emlak Ofisi Arşivine Alındı</b> ({agent_name} — FSBO'ya gitmez)")
            return

        if action == "fsbo":
            if db.is_agency_item(it):
                await _edit_channel_post(f"🏢 <b>Emlak Ofisi Arşivinde</b> — FSBO aramasına yönlendirilmez.")
                return
            day_kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("⏰ +3 Gün", callback_data=f"rev:fsbo_save:{rev_id}:3"),
                        InlineKeyboardButton("⏰ +7 Gün", callback_data=f"rev:fsbo_save:{rev_id}:7"),
                        InlineKeyboardButton("⏰ +15 Gün", callback_data=f"rev:fsbo_save:{rev_id}:15"),
                    ],
                    [
                        InlineKeyboardButton("⏰ +25 Gün", callback_data=f"rev:fsbo_save:{rev_id}:25"),
                        InlineKeyboardButton("⏰ +30 Gün", callback_data=f"rev:fsbo_save:{rev_id}:30"),
                        InlineKeyboardButton("⏰ +60 Gün", callback_data=f"rev:fsbo_save:{rev_id}:60"),
                    ],
                ]
            )
            await _edit_channel_post(f"⏳ <b>FSBO Süresi Seçiliyor...</b> ({agent_name})")
            try:
                await context.bot.send_message(
                    chat_id=uid,
                    text=(
                        f"⏰ <b>FSBO Hatırlatma Süresi Seçin — İlan #{rev_id}</b>\n\n"
                        f"📌 <b>{it['title']}</b>\n"
                        "Görev size atanacak (48 saat gecikirse ortak havuza düşer). Kaç gün sonra hatırlatılsın?"
                    ),
                    reply_markup=day_kb,
                    parse_mode=ParseMode.HTML,
                )
            except Exception as exc:
                logger.warning("FSBO gün seçimi DM gönderilemedi (%s): %s", uid, exc)
            return

        if action == "call":
            db.update_review_listing_status(rev_id, "inceleniyor", assigned_to=uid)
            re_kb = InlineKeyboardMarkup(
                [[InlineKeyboardButton("📞 Bilgileri Tekrar Önüme Getir", callback_data=f"chrev:call:{rev_id}")]]
            )
            await _edit_channel_post(f"📞 <b>Arıyor: {agent_name}</b>", reply_kb=re_kb)

            call_kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("⏰ FSBO (+25 Gün)", callback_data=f"rev:to_fsbo:{rev_id}"),
                        InlineKeyboardButton("➕ Portföye Çevir", callback_data=f"convert:rev:{rev_id}"),
                    ],
                    [
                        InlineKeyboardButton("📞 Arandı (Tamam)", callback_data=f"rev:st:{rev_id}:arandi"),
                        InlineKeyboardButton("🚫 Uygun Değil", callback_data=f"rev:st:{rev_id}:uygun_degil"),
                    ],
                    [InlineKeyboardButton("💬 FSBO İtiraz Kartları", callback_data="fsbo:scripts")],
                ]
            )
            seller_badge = f" ({it['seller_type']})" if it.get("seller_type") else ""
            ext_str = f" | No: <code>{it['external_id']}</code>" if it.get("external_id") else ""
            call_text = (
                f"📞 <b>ARAMA KARTI — İlan #{rev_id}</b>{ext_str}\n\n"
                f"📌 <b>{it['title']}</b>\n"
                f"👤 Yayınlayan: <b>{it.get('advertiser_name') or '-'}</b>{seller_badge}\n"
                f"📱 Telefon: <code>{it.get('advertiser_phone') or '-'}</code>\n"
                f"💰 Fiyat: <b>{format_price(it['price']) if it.get('price') else '-'}</b>\n"
                f"📍 Konum: {it.get('location_text') or '-'}\n"
                f"📐 Özellik: {it.get('specs_text') or '-'} | 🗓 {it.get('listing_date') or '-'}\n"
                f"🔗 {it['url']}\n\n"
                "💬 <i>Kısa Giriş: \"Merhaba, ben İmza GYO'dan arıyorum. Bölgenizde aktif alıcılarımız var, mülkünüz hâlâ satılık/kiralık mı?\"</i>"
            )
            try:
                urls = _get_item_photo_urls(it)
                if len(urls) > 1:
                    try:
                        await context.bot.send_media_group(
                            chat_id=uid,
                            media=[InputMediaPhoto(media=u) for u in urls],
                        )
                    except Exception:
                        pass
                elif len(urls) == 1:
                    try:
                        await context.bot.send_photo(
                            chat_id=uid,
                            photo=urls[0],
                            caption=call_text[:1020],
                            reply_markup=call_kb,
                            parse_mode=ParseMode.HTML,
                        )
                        return
                    except Exception:
                        pass
                await context.bot.send_message(
                    chat_id=uid,
                    text=call_text,
                    reply_markup=call_kb,
                    parse_mode=ParseMode.HTML,
                )
            except Exception as exc:
                logger.warning("Arama kartı DM gönderilemedi (%s): %s", uid, exc)
            return

    # -------------------- İNCELENECEK İLANLAR HAVUZU --------------------
    if data == "menu:review" or data.startswith("rev:list:"):
        status_filter = data.split(":")[2] if data.startswith("rev:list:") else "all"
        db_status = None if status_filter == "all" else status_filter
        raw_items = db.list_review_listings(status=db_status, limit=60)
        items, reg_info = db.filter_items_for_agent(
            query.from_user.id,
            raw_items,
            loc_field="location_text",
            unfinished_statuses={"yeni", "inceleniyor"},
        )
        items = items[:20]
        filter_row = [
            InlineKeyboardButton("🆕 Yeni", callback_data="rev:list:yeni"),
            InlineKeyboardButton("👀 İnceleniyor", callback_data="rev:list:inceleniyor"),
            InlineKeyboardButton("📞 Arandı", callback_data="rev:list:arandi"),
        ]
        filter_row2 = [
            InlineKeyboardButton("🏢 Ofis Arşivi", callback_data="rev:list:emlak_ofisi"),
            InlineKeyboardButton("📋 Tümü", callback_data="rev:list:all"),
        ]
        buttons = [
            [InlineKeyboardButton("🏘 Mahalle Mahalle Tek Tek İncele (Fotoğraflı)", callback_data="rev:nb_list")],
            filter_row,
            filter_row2,
        ]
        rev_icons = {"yeni": "🆕", "inceleniyor": "👀", "arandi": "📞", "fsbo_aktarildi": "⏰", "portfoy_oldu": "✅"}
        for it in items:
            ico = rev_icons.get(it["status"], "🔹")
            p_str = format_price(it["price"]) if it.get("price") else "-"
            buttons.append(
                [
                    InlineKeyboardButton(
                        f"{ico} {it['title'][:30]} | {p_str}",
                        callback_data=f"rev:view:{it['id']}",
                    )
                ]
            )
        buttons.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")])
        reg_note = ""
        if reg_info["my_regions"]:
            regs_str = ", ".join(reg_info["my_regions"])
            if reg_info["restricted_to_own"]:
                reg_note = f"\n📍 <b>Bölgeniz ({regs_str}):</b> Kendi bölgenizdeki açık ilanlar bitmeden diğer bölgeler gösterilmez."
            else:
                reg_note = f"\n📍 <b>Bölgeniz ({regs_str}):</b> Bölgeniz tamamlandı; boştaki diğer bölgeler de açık."
        await _safe_edit_or_send(
            query,
            f"🔍 <b>İncelenecek İlanlar ({len(items)})</b>{reg_note}\n"
            "<i>Chrome eklentisinden veya sohbete yapıştırdığınız Sahibinden/Hepsiemlak linkleri burada toplanır.</i>",
            context=context,
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("rev:view:"):
        rev_id = int(data.split(":")[2])
        it = db.get_review_listing(rev_id)
        if not it:
            await _safe_edit_or_send(query, "İlan kaydı bulunamadı.", context=context, reply_markup=_main_menu_keyboard(query.from_user.id))
            return
        rev_labels = {
            "yeni": "🆕 Yeni",
            "inceleniyor": "👀 İnceleniyor",
            "arandi": "📞 Arandı",
            "uygun_degil": "🚫 Uygun Değil",
            "fsbo_aktarildi": "⏰ FSBO'ya Aktarıldı",
            "portfoy_oldu": "✅ Portföy Oldu",
        }
        assignee = "-"
        if it.get("assigned_to"):
            ag = db.get_agent(int(it["assigned_to"]))
            assignee = ag["full_name"] if ag else str(it["assigned_to"])
        kb_rows = []
        if str(it.get("url") or "").startswith("http"):
            kb_rows.append([InlineKeyboardButton("🔗 İlanı Tarayıcıda Aç", url=it["url"])])
        kb_rows.extend(
            [
                [
                    InlineKeyboardButton("👀 Ben İnceliyorum", callback_data=f"rev:claim:{rev_id}"),
                    InlineKeyboardButton("📞 Arandı", callback_data=f"rev:st:{rev_id}:arandi"),
                ],
                [
                    InlineKeyboardButton("⏰ FSBO Takibe Al (+25 Gün)", callback_data=f"rev:to_fsbo:{rev_id}"),
                    InlineKeyboardButton("➕ Portföye Çevir", callback_data=f"convert:rev:{rev_id}"),
                ],
                [InlineKeyboardButton("🚫 Uygun Değil", callback_data=f"rev:st:{rev_id}:uygun_degil")],
                [InlineKeyboardButton("⬅️ İncelenecek İlanlar", callback_data="menu:review")],
            ]
        )
        kb = InlineKeyboardMarkup(kb_rows)
        seller_badge = f" <i>({it['seller_type']})</i>" if it.get("seller_type") else ""
        m2_bits = []
        if it.get("gross_sqm"):
            m2_bits.append(f"Brüt: {it['gross_sqm']} m²")
        if it.get("net_sqm"):
            m2_bits.append(f"Net: {it['net_sqm']} m²")
        m2_str = f"\n📏 m²: <b>{' / '.join(m2_bits)}</b>" if m2_bits else ""
        await _safe_edit_or_send(
            query,
            f"🔍 <b>İncelenecek İlan #{rev_id}</b> ({it['portal'].capitalize()})\n\n"
            f"📌 <b>{it['title']}</b>\n"
            f"👤 Yayınlayan: <b>{it.get('advertiser_name') or '-'}</b>{seller_badge}\n"
            f"📞 Telefon: <b>{it.get('advertiser_phone') or '-'}</b>\n"
            f"💰 Fiyat: <b>{format_price(it['price']) if it.get('price') else '-'}</b>\n"
            f"📍 Konum: {it.get('location_text') or '-'}\n"
            f"🗓 İlan Tarihi: {it.get('listing_date') or '-'}\n"
            f"📐 Özellik: {it.get('specs_text') or '-'}{m2_str}\n"
            f"📊 Durum: <b>{rev_labels.get(it['status'], it['status'])}</b> | 👤 İlgilenen: <b>{assignee}</b>\n"
            f"🔗 {it['url']}",
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("rev:claim:"):
        rev_id = int(data.split(":")[2])
        db.update_review_listing_status(rev_id, "inceleniyor", assigned_to=query.from_user.id)
        it = db.get_review_listing(rev_id)
        if it:
            await query.edit_message_text(
                f"👀 <b>{it['title']}</b> sizin üzerinize alındı (İnceleniyor).",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ İlana Dön", callback_data=f"rev:view:{rev_id}")]]),
                parse_mode=ParseMode.HTML,
            )
        return

    if data.startswith("rev:st:"):
        _, _, rev_id_s, new_st = data.split(":")
        rev_id = int(rev_id_s)
        db.update_review_listing_status(rev_id, new_st, assigned_to=query.from_user.id)
        await query.edit_message_text(
            f"✅ İlan durumu güncellendi: <b>{new_st}</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ İncelenecek İlanlar", callback_data="menu:review")]]),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("rev:to_fsbo:"):
        rev_id = int(data.split(":")[2])
        it = db.get_review_listing(rev_id)
        if not it:
            return
        if db.is_agency_item(it):
            await _safe_edit_or_send(
                query,
                f"🏢 <b>{it['title']}</b>\n\nBu ilan <b>Emlak Ofisi</b> olarak işaretli olduğu için FSBO aramasına yönlendirilmez; ofis arşivinde saklanır.",
                context=context,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ İlan Kartına Dön", callback_data=f"rev:view:{rev_id}")]]),
                parse_mode=ParseMode.HTML,
            )
            return
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("⏰ +3 Gün", callback_data=f"rev:fsbo_save:{rev_id}:3"),
                    InlineKeyboardButton("⏰ +7 Gün", callback_data=f"rev:fsbo_save:{rev_id}:7"),
                    InlineKeyboardButton("⏰ +15 Gün", callback_data=f"rev:fsbo_save:{rev_id}:15"),
                ],
                [
                    InlineKeyboardButton("⏰ +25 Gün", callback_data=f"rev:fsbo_save:{rev_id}:25"),
                    InlineKeyboardButton("⏰ +30 Gün", callback_data=f"rev:fsbo_save:{rev_id}:30"),
                    InlineKeyboardButton("⏰ +60 Gün", callback_data=f"rev:fsbo_save:{rev_id}:60"),
                ],
                [InlineKeyboardButton("⬅️ İlana Dön", callback_data=f"rev:view:{rev_id}")],
            ]
        )
        await _safe_edit_or_send(
            query,
            f"⏰ <b>FSBO Hatırlatma Süresi Seçin — İlan #{rev_id}</b>\n\n"
            "Görev yalnızca size atanır (son arama tarihinden 48 saat geçerse ortak havuza düşer):",
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("rev:fsbo_save:"):
        _, _, rev_id_s, days_s = data.split(":")
        rev_id, days = int(rev_id_s), int(days_s)
        it = db.get_review_listing(rev_id)
        if not it:
            return
        uid = query.from_user.id
        from services.normalizer import normalize_property_type
        inferred_pt = normalize_property_type(f"{it.get('title','')} {it.get('url','')} {it.get('specs_text','')}")
        lead = db.add_fsbo_lead(
            {
                "created_by": uid,
                "assigned_to": uid,
                "owner_name": it.get("advertiser_name") or it["title"][:45],
                "phone": it.get("advertiser_phone") or "",
                "district": it.get("location_text") or "Kütahya / Merkez",
                "property_type": inferred_pt,
                "price": int(it.get("price") or 0),
                "gross_sqm": int(it.get("gross_sqm") or 0),
                "net_sqm": int(it.get("net_sqm") or 0),
                "listing_url": it["url"],
                "photo_url": it.get("photo_url") or "",
                "photo_urls_json": it.get("photo_urls_json") or "[]",
                "external_id": it.get("external_id") or "",
                "specs_text": it.get("specs_text") or "",
                "advertiser_name": it.get("advertiser_name") or "",
                "seller_type": it.get("seller_type") or "",
                "next_call_at": reminder_iso_from_days(days),
                "status": "yeni",
                "notes": f"İnceleme #{rev_id} ({it.get('seller_type') or ''} {it.get('specs_text', '')})".strip(),
            }
        )
        db.update_review_listing_status(rev_id, "fsbo_aktarildi", assigned_to=uid)
        await _safe_edit_or_send(
            query,
            f"⏰ <b>FSBO Takibe Aktarıldı (#{lead['id']})!</b>\n"
            f"<b>{days} gün sonrası</b> ({lead['next_call_at'][:10]}) için size özel atandı.",
            context=context,
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("📞 FSBO Kaydını Aç", callback_data=f"fsbo:view:{lead['id']}")],
                    [InlineKeyboardButton("⬅️ İncelenecek İlanlar", callback_data="menu:review")],
                ]
            ),
            parse_mode=ParseMode.HTML,
        )
        return

    if data == "rev:nb_list":
        raw_items = db.list_review_listings(status=None, limit=200)
        raw_items = [it for it in raw_items if not db.is_agency_item(it)]
        allowed, _ = db.filter_items_for_agent(
            query.from_user.id,
            raw_items,
            loc_field="location_text",
            unfinished_statuses={"yeni", "inceleniyor"},
        )
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for it in allowed:
            nb = _extract_nb_label(it.get("location_text") or "")
            groups.setdefault(nb, []).append(it)
        if not groups:
            await _safe_edit_or_send(
                query,
                "🔍 Bölgenizde incelenecek ilan bulunmuyor.",
                context=context,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Geri", callback_data="menu:review")]]),
            )
            return
        nb_names = sorted(groups.keys(), key=lambda k: (-len(groups[k]), k))
        context.user_data["rev_nbs"] = nb_names
        rows = [
            [InlineKeyboardButton(f"🏘 {nb} ({len(groups[nb])} ilan)", callback_data=f"rev:walk:{idx}:0")]
            for idx, nb in enumerate(nb_names)
        ]
        rows.append([InlineKeyboardButton("⬅️ İncelenecek İlanlar", callback_data="menu:review")])
        await _safe_edit_or_send(
            query,
            "🏘 <b>Mahalle Seçin (Tek Tek Fotoğraflı İnceleme)</b>\n\nHangi mahalledeki ilanları tek tek incelemek istersiniz?",
            context=context,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("rev:walk:") or data.startswith("rev:wact:"):
        parts = data.split(":")
        if data.startswith("rev:wact:"):
            _, _, rev_id_s, act, nb_idx_s, pos_s = parts
            rev_id, nb_idx, pos = int(rev_id_s), int(nb_idx_s), int(pos_s)
            if act == "claim":
                db.update_review_listing_status(rev_id, "inceleniyor", assigned_to=query.from_user.id)
            elif act == "arandi":
                db.update_review_listing_status(rev_id, "arandi", assigned_to=query.from_user.id)
                pos += 1
            elif act == "uygun_degil":
                db.update_review_listing_status(rev_id, "uygun_degil", assigned_to=query.from_user.id)
                pos += 1
        else:
            nb_idx, pos = int(parts[2]), int(parts[3])

        nb_names = context.user_data.get("rev_nbs", [])
        if not (0 <= nb_idx < len(nb_names)):
            await _safe_edit_or_send(query, "Mahalle listesi yenilendi.", context=context, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏘 Mahalle Seç", callback_data="rev:nb_list")]]))
            return
        nb_name = nb_names[nb_idx]
        raw_items = db.list_review_listings(status=None, limit=200)
        allowed, _ = db.filter_items_for_agent(
            query.from_user.id,
            raw_items,
            loc_field="location_text",
            unfinished_statuses={"yeni", "inceleniyor"},
        )
        nb_items = [it for it in allowed if _extract_nb_label(it.get("location_text") or "") == nb_name]
        if not nb_items:
            await _safe_edit_or_send(
                query,
                f"✅ <b>{nb_name}</b> mahallesindeki inceleme ilanları tamamlandı!",
                context=context,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏘 Diğer Mahalleler", callback_data="rev:nb_list")]]),
                parse_mode=ParseMode.HTML,
            )
            return
        pos = max(0, min(pos, len(nb_items) - 1))
        it = nb_items[pos]
        rev_id = it["id"]
        nav_row = []
        if pos > 0:
            nav_row.append(InlineKeyboardButton("⬅️ Önceki", callback_data=f"rev:walk:{nb_idx}:{pos - 1}"))
        nav_row.append(InlineKeyboardButton(f"{pos + 1} / {len(nb_items)}", callback_data="noop"))
        if pos + 1 < len(nb_items):
            nav_row.append(InlineKeyboardButton("Sonraki ➡️", callback_data=f"rev:walk:{nb_idx}:{pos + 1}"))
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("👀 İnceliyorum", callback_data=f"rev:wact:{rev_id}:claim:{nb_idx}:{pos}"),
                    InlineKeyboardButton("📞 Arandı", callback_data=f"rev:wact:{rev_id}:arandi:{nb_idx}:{pos}"),
                ],
                [
                    InlineKeyboardButton("⏰ FSBO (+25 Gün)", callback_data=f"rev:to_fsbo:{rev_id}"),
                    InlineKeyboardButton("➕ Portföye Çevir", callback_data=f"convert:rev:{rev_id}"),
                ],
                [InlineKeyboardButton("🚫 Uygun Değil", callback_data=f"rev:wact:{rev_id}:uygun_degil:{nb_idx}:{pos}")],
                nav_row,
                [InlineKeyboardButton("🏘 Mahalle Listesi", callback_data="rev:nb_list")],
            ]
        )
        seller_badge = f" ({it['seller_type']})" if it.get("seller_type") else ""
        caption = (
            f"🏘 <b>{nb_name}</b> — İlan <b>{pos + 1}/{len(nb_items)}</b>\n\n"
            f"📌 <b>{it['title']}</b>\n"
            f"👤 Yayınlayan: <b>{it.get('advertiser_name') or '-'}</b>{seller_badge}\n"
            f"📞 Telefon: <code>{it.get('advertiser_phone') or '-'}</code>\n"
            f"💰 Fiyat: <b>{format_price(it['price']) if it.get('price') else '-'}</b>\n"
            f"📐 {it.get('specs_text') or '-'} | 🗓 {it.get('listing_date') or '-'}\n"
            f"🔗 {it['url']}"
        )
        await _send_card_with_optional_photo(query.message.chat_id, context, it.get("photo_url") or "", caption, kb)
        return

    # -------------------- FSBO & TAKİP CRM --------------------
    if data == "menu:fsbo":
        raw_due = db.list_fsbo_leads(only_due=True, limit=60)
        due, _ = db.filter_items_for_agent(
            query.from_user.id,
            raw_due,
            loc_field="district",
            unfinished_statuses={"yeni", "ulasilamadi", "tekrar_ara", "randevu"},
        )
        rows = [
            [InlineKeyboardButton("🏘 Mahalle Mahalle Tek Tek Ara (Fotoğraflı)", callback_data="fsbo:nb_list")],
            [InlineKeyboardButton("➕ Yeni FSBO / İlan Linki Ekle", callback_data="fsbo:add")],
            [InlineKeyboardButton(f"⏰ Bugün Aranacaklar ({len(due)})", callback_data="fsbo:due")],
            [InlineKeyboardButton("📋 Tüm FSBO & Eski Kayıtlar", callback_data="fsbo:all")],
            [InlineKeyboardButton("💬 FSBO İtiraz Karşılama Kartları", callback_data="fsbo:scripts")],
            [InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")],
        ]
        mini_url = _get_mini_app_url(query.from_user.id)
        if mini_url:
            rows.insert(0, [InlineKeyboardButton("🃏 Mini App: Kaydırmalı FSBO", web_app=WebAppInfo(url=mini_url))])
        kb = InlineKeyboardMarkup(rows)
        await _safe_edit_or_send(
            query,
            "📞 <b>FSBO & Eski Müşteri Takip (CRM)</b>\n\n"
            "• <b>Mahalle Mahalle Tek Tek Ara:</b> Kendi bölgenizdeki kayıtları mahalle seçip fotoğraflarıyla tek tek görerek arayın.\n"
            "• İlan süresi dolmadan 25. günde otomatik hatırlatma alın!",
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return

    if data == "fsbo:nb_list":
        raw_leads = db.list_fsbo_leads(only_due=False, limit=200)
        open_leads = [
            l for l in raw_leads
            if l.get("status") not in ("portfoye_donustu", "olumsuz")
            and "emlak ofisi" not in (l.get("notes") or "").lower()
        ]
        allowed, reg_info = db.filter_items_for_agent(
            query.from_user.id,
            open_leads,
            loc_field="district",
            unfinished_statuses={"yeni", "ulasilamadi", "tekrar_ara", "randevu"},
        )
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for l in allowed:
            nb = _extract_nb_label(l.get("district") or "")
            groups.setdefault(nb, []).append(l)
        if not groups:
            await _safe_edit_or_send(
                query,
                "📞 Bölgenizde aranacak açık FSBO kaydı bulunmuyor.",
                context=context,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")]]),
            )
            return
        nb_names = sorted(groups.keys(), key=lambda k: (-len(groups[k]), k))
        context.user_data["fsbo_nbs"] = nb_names
        rows = [
            [InlineKeyboardButton(f"🏘 {nb} ({len(groups[nb])} kayıt)", callback_data=f"fsbo:walk:{idx}:0")]
            for idx, nb in enumerate(nb_names)
        ]
        rows.append([InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")])
        reg_note = ""
        if reg_info["my_regions"]:
            reg_note = f"\n📍 <i>Bölgeniz: {', '.join(reg_info['my_regions'])}</i>"
        await _safe_edit_or_send(
            query,
            f"🏘 <b>FSBO Arama — Mahalle Seçin</b>{reg_note}\n\nHangi mahalledeki portföyleri fotoğraflarıyla tek tek inceleyip aramak istersiniz?",
            context=context,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("fsbo:walk:") or data.startswith("fsbo:wst:") or data.startswith("fsbo:wrem:"):
        parts = data.split(":")
        if data.startswith("fsbo:wst:"):
            _, _, fid_s, new_st, nb_idx_s, pos_s = parts
            fid, nb_idx, pos = int(fid_s), int(nb_idx_s), int(pos_s)
            db.update_fsbo_status(fid, new_st)
            pos += 1
        elif data.startswith("fsbo:wrem:"):
            _, _, fid_s, days_s, nb_idx_s, pos_s = parts
            fid, days, nb_idx, pos = int(fid_s), int(days_s), int(nb_idx_s), int(pos_s)
            db.set_fsbo_reminder(fid, reminder_iso_from_days(days))
            db.update_fsbo_status(fid, "ulasilamadi" if days == 3 else "tekrar_ara")
            pos += 1
        else:
            nb_idx, pos = int(parts[2]), int(parts[3])

        nb_names = context.user_data.get("fsbo_nbs", [])
        if not (0 <= nb_idx < len(nb_names)):
            await _safe_edit_or_send(query, "Mahalle listesi yenilendi.", context=context, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏘 Mahalle Seç", callback_data="fsbo:nb_list")]]))
            return
        nb_name = nb_names[nb_idx]
        raw_leads = db.list_fsbo_leads(only_due=False, limit=200)
        open_leads = [l for l in raw_leads if l.get("status") not in ("portfoye_donustu", "olumsuz")]
        allowed, _ = db.filter_items_for_agent(
            query.from_user.id,
            open_leads,
            loc_field="district",
            unfinished_statuses={"yeni", "ulasilamadi", "tekrar_ara", "randevu"},
        )
        nb_leads = [l for l in allowed if _extract_nb_label(l.get("district") or "") == nb_name]
        if not nb_leads:
            await _safe_edit_or_send(
                query,
                f"🎉 <b>{nb_name}</b> mahallesindeki tüm açık FSBO aramaları tamamlandı!",
                context=context,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏘 Diğer Mahalleler", callback_data="fsbo:nb_list")]]),
                parse_mode=ParseMode.HTML,
            )
            return
        pos = max(0, min(pos, len(nb_leads) - 1))
        l = nb_leads[pos]
        fid = l["id"]
        nav_row = []
        if pos > 0:
            nav_row.append(InlineKeyboardButton("⬅️ Önceki", callback_data=f"fsbo:walk:{nb_idx}:{pos - 1}"))
        nav_row.append(InlineKeyboardButton(f"{pos + 1} / {len(nb_leads)}", callback_data="noop"))
        if pos + 1 < len(nb_leads):
            nav_row.append(InlineKeyboardButton("Sonraki ➡️", callback_data=f"fsbo:walk:{nb_idx}:{pos + 1}"))
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("📅 Randevu Alındı", callback_data=f"fsbo:wst:{fid}:randevu:{nb_idx}:{pos}"),
                    InlineKeyboardButton("🚫 Olumsuz", callback_data=f"fsbo:wst:{fid}:olumsuz:{nb_idx}:{pos}"),
                ],
                [
                    InlineKeyboardButton("📵 Ulaşılamadı (+3g)", callback_data=f"fsbo:wrem:{fid}:3:{nb_idx}:{pos}"),
                    InlineKeyboardButton("⏰ +25 Gün Hatırlat", callback_data=f"fsbo:wrem:{fid}:25:{nb_idx}:{pos}"),
                ],
                [InlineKeyboardButton("➕ Portföye Çevir", callback_data=f"convert:fsbo:{fid}")],
                nav_row,
                [
                    InlineKeyboardButton("💬 İtiraz Kartları", callback_data="fsbo:scripts"),
                    InlineKeyboardButton("🏘 Mahalleler", callback_data="fsbo:nb_list"),
                ],
            ]
        )
        caption = (
            f"🏘 <b>{nb_name}</b> — FSBO <b>{pos + 1}/{len(nb_leads)}</b>\n\n"
            f"👤 <b>{l['owner_name']}</b>\n"
            f"📞 Telefon: <code>{l['phone'] or '-'}</code>\n"
            f"🏠 {l['property_type']} | 💰 <b>{format_price(l['price']) if l['price'] else '-'}</b>\n"
            f"📊 Durum: {FSBO_STATUS_LABELS.get(l['status'], l['status'])}\n"
            f"📝 {l.get('notes') or '-'}\n"
            + (f"🔗 {l['listing_url']}" if l.get("listing_url") else f"📍 {l.get('district', '-')}")
        )
        await _send_card_with_optional_photo(query.message.chat_id, context, l.get("photo_url") or "", caption, kb)
        return

    if data in ("fsbo:due", "fsbo:all"):
        only_due = data == "fsbo:due"
        raw_leads = db.list_fsbo_leads(only_due=only_due, limit=60)
        leads, reg_info = db.filter_items_for_agent(
            query.from_user.id,
            raw_leads,
            loc_field="district",
            unfinished_statuses={"yeni", "ulasilamadi", "tekrar_ara", "randevu"},
        )
        leads = leads[:20]
        if not leads:
            msg = "⏰ Bugün için bölgenizde zamanı gelen FSBO araması yok!" if only_due else "📋 Bölgenizde görüntülenecek FSBO kaydı yok."
            await query.edit_message_text(
                msg,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")]]),
            )
            return
        buttons = [
            [
                InlineKeyboardButton(
                    f"{FSBO_STATUS_LABELS.get(l['status'], l['status'])[:2]} {l['owner_name']} | {l['property_type']} | {l['next_call_at'][:10] if l['next_call_at'] else '-'}",
                    callback_data=f"fsbo:view:{l['id']}",
                )
            ]
            for l in leads
        ]
        buttons.append([InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")])
        title = f"⏰ <b>Bugün Aranacaklar ({len(leads)})</b>" if only_due else f"📋 <b>Tüm FSBO & Eski Kayıtlar ({len(leads)})</b>"
        if reg_info["my_regions"]:
            regs_str = ", ".join(reg_info["my_regions"])
            title += f"\n<i>📍 Bölgeniz: {regs_str} (Diğer danışmanlara atanan bölgeler gizlidir.)</i>"
        await query.edit_message_text(title, reply_markup=InlineKeyboardMarkup(buttons), parse_mode=ParseMode.HTML)
        return

    if data.startswith("fsbo:claim:"):
        fid = int(data.split(":")[2])
        db.assign_fsbo_lead(fid, query.from_user.id)
        data = f"fsbo:view:{fid}"

    if data.startswith("fsbo:view:"):
        fid = int(data.split(":")[2])
        l = db.get_fsbo_lead(fid)
        if not l:
            return
        assigned_id = int(l.get("assigned_to") or 0)
        if assigned_id:
            ag = db.get_agent(assigned_id)
            owner_lbl = ag["full_name"] if ag else str(assigned_id)
        else:
            owner_lbl = "🔓 Ortak Havuzda"
        rows = [
            [
                InlineKeyboardButton("⏰ +3 Gün", callback_data=f"fsbo:rem:{fid}:3"),
                InlineKeyboardButton("⏰ +7 Gün", callback_data=f"fsbo:rem:{fid}:7"),
                InlineKeyboardButton("⏰ +15 Gün", callback_data=f"fsbo:rem:{fid}:15"),
            ],
            [
                InlineKeyboardButton("⏰ +25 Gün", callback_data=f"fsbo:rem:{fid}:25"),
                InlineKeyboardButton("⏰ +30 Gün", callback_data=f"fsbo:rem:{fid}:30"),
                InlineKeyboardButton("⏰ +60 Gün", callback_data=f"fsbo:rem:{fid}:60"),
            ],
            [
                InlineKeyboardButton("📅 Randevu", callback_data=f"fsbo:st:{fid}:randevu"),
                InlineKeyboardButton("🚫 Olumsuz", callback_data=f"fsbo:st:{fid}:olumsuz"),
                InlineKeyboardButton("✅ Portföy Oldu", callback_data=f"fsbo:st:{fid}:portfoye_donustu"),
            ],
        ]
        if not assigned_id:
            rows.insert(0, [InlineKeyboardButton("🙋‍♂️ Görevi Üstlen (Bana Ata)", callback_data=f"fsbo:claim:{fid}")])
        rows.extend(
            [
                [InlineKeyboardButton("➕ Portföye Çevir", callback_data=f"convert:fsbo:{fid}")],
                [InlineKeyboardButton("💬 İtiraz Kartları", callback_data="fsbo:scripts")],
                [InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")],
            ]
        )
        kb = InlineKeyboardMarkup(rows)
        await _safe_edit_or_send(
            query,
            f"📞 <b>FSBO Kaydı #{fid}</b>\n\n"
            f"👤 <b>{l['owner_name']}</b>\n"
            f"📞 <code>{l['phone'] or '-'}</code>\n"
            f"🏠 {l['property_type']} | 💰 {format_price(l['price']) if l['price'] else '-'}\n"
            f"📊 Durum: {FSBO_STATUS_LABELS.get(l['status'], l['status'])} | 🎯 Sorumlu: <b>{owner_lbl}</b>\n"
            f"⏰ Sonraki Arama: <b>{l['next_call_at'][:10] if l['next_call_at'] else 'Yok'}</b>\n"
            + (f"🔗 {l['listing_url']}" if l["listing_url"] else f"📍 {l['district']}"),
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("fsbo:rem:"):
        _, _, fid_s, days_s = data.split(":")
        fid, days = int(fid_s), int(days_s)
        iso = reminder_iso_from_days(days)
        db.set_fsbo_reminder(fid, iso)
        await query.edit_message_text(
            f"⏰ Hatırlatma <b>{days} gün sonraya ({iso[:10]})</b> kuruldu!",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kayda Dön", callback_data=f"fsbo:view:{fid}")]]),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("fsbo:st:"):
        _, _, fid_s, new_st = data.split(":")
        fid = int(fid_s)
        db.update_fsbo_status(fid, new_st)
        await query.edit_message_text(
            f"✅ Durum <b>{FSBO_STATUS_LABELS.get(new_st, new_st)}</b> olarak güncellendi!",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kayda Dön", callback_data=f"fsbo:view:{fid}")]]),
            parse_mode=ParseMode.HTML,
        )
        return

    if data == "fsbo:scripts":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🚫 \"Emlakçıyla çalışmıyorum\"", callback_data="fsbo:sc:no_agency")],
                [InlineKeyboardButton("💰 \"Komisyon vermek istemiyorum\"", callback_data="fsbo:sc:commission")],
                [InlineKeyboardButton("🏠 \"Önce kendim deneyeceğim\"", callback_data="fsbo:sc:try_myself")],
                [InlineKeyboardButton("⏰ 25. Gün / Süre Dolarken Arama", callback_data="fsbo:sc:expiring")],
                [InlineKeyboardButton("⬅️ FSBO Menüsü", callback_data="menu:fsbo")],
            ]
        )
        await query.edit_message_text("💬 Hangi itiraz / senaryo kartını açmak istersiniz?", reply_markup=kb)
        return

    if data.startswith("fsbo:sc:"):
        key = data.split(":")[2]
        await query.edit_message_text(
            OBJECTION_CARDS.get(key, "Kart bulunamadı."),
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Kartlar", callback_data="fsbo:scripts")]]),
            parse_mode=ParseMode.HTML,
        )
        return

    # -------------------- DANIŞMAN YÖNETİMİ (ADMIN) --------------------
    if data == "menu:agents":
        if not db.is_admin(query.from_user.id):
            return
        agents = db.list_agents()
        rows = []
        for a in agents:
            icon = "👑" if a["role"] == "admin" else ("🟢" if a["status"] == "approved" else ("🟡" if a["status"] == "pending" else "🔴"))
            regs = (a.get("assigned_regions") or "").strip()
            reg_tag = f" 📍{regs[:18]}" if regs else ""
            label = f"{icon} {a['full_name']}{reg_tag}"
            if a["role"] == "admin":
                rows.append([InlineKeyboardButton(f"{label} (Yönetici)", callback_data="noop")])
            elif a["status"] == "approved":
                rows.append([InlineKeyboardButton(label, callback_data=f"adm:agent:{a['telegram_user_id']}")])
            else:
                rows.append([InlineKeyboardButton(f"{label} — ✅ Onayla", callback_data=f"adm:approve:{a['telegram_user_id']}")])
        rows.append([InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")])
        await query.edit_message_text(
            "👥 <b>Danışman & Bölge Yönetimi</b>\nOnaylamak veya bölge atamak için danışmana tıklayın:",
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("adm:agent:"):
        if not db.is_admin(query.from_user.id):
            return
        target_id = int(data.split(":")[2])
        ag = db.get_agent(target_id)
        if not ag:
            return
        regs = db.get_agent_regions(target_id)
        reg_text = ", ".join(regs) if regs else "<i>Atanmamış (Boştaki tüm bölgeleri görür)</i>"
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📍 Bölge Ata / Düzenle (Liste)", callback_data=f"adm:regions:{target_id}:0")],
                [InlineKeyboardButton("✍️ Bölge Adını Elle Yaz", callback_data=f"adm:regions_txt:{target_id}")],
                [InlineKeyboardButton("🧹 Atanan Bölgeleri Temizle", callback_data=f"adm:regions_clear:{target_id}")],
                [InlineKeyboardButton("🚫 Danışman Yetkisini Kapat", callback_data=f"adm:revoke:{target_id}")],
                [InlineKeyboardButton("⬅️ Danışman Listesi", callback_data="menu:agents")],
            ]
        )
        await query.edit_message_text(
            f"👤 <b>{ag['full_name']}</b>\n"
            f"📞 {ag.get('phone') or '-'} | ID: <code>{target_id}</code>\n"
            f"📍 <b>Atanan Bölgeler:</b> {reg_text}\n\n"
            "<i>Bir danışmana bölge atadığınızda:\n"
            "• O bölgedeki FSBO ve inceleme ilanları diğer danışmanlara gizlenir.\n"
            "• Kendi bölgesindeki açık kayıtları bitirmeden diğer bölgeleri göremez.</i>",
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("adm:regions:") or data.startswith("adm:reg_tog:"):
        if not db.is_admin(query.from_user.id):
            return
        parts = data.split(":")
        target_id = int(parts[2])
        pool = KUTAHYA_MERKEZ_NEIGHBORHOODS + [d for d in DISTRICTS_BY_CITY.get(DEFAULT_CITY, []) if d != DEFAULT_DISTRICT]
        if data.startswith("adm:reg_tog:"):
            idx = int(parts[3])
            page = int(parts[4])
            reg_name = pool[idx]
            cur_regs = db.get_agent_regions(target_id)
            cur_norms = {db._tr_norm(r): r for r in cur_regs}
            key = db._tr_norm(reg_name)
            if key in cur_norms:
                cur_regs = [r for r in cur_regs if db._tr_norm(r) != key]
            else:
                cur_regs.append(reg_name)
            db.set_agent_regions(target_id, cur_regs)
        else:
            page = int(parts[3])

        cur_regs = db.get_agent_regions(target_id)
        cur_norms = {db._tr_norm(r) for r in cur_regs}
        other_norms = {db._tr_norm(r) for r in db.get_other_agents_regions(target_id)}
        per_page = 14
        start = page * per_page
        end = min(start + per_page, len(pool))
        rows: List[List[InlineKeyboardButton]] = []
        pair: List[InlineKeyboardButton] = []
        for idx in range(start, end):
            rname = pool[idx]
            rn = db._tr_norm(rname)
            if rn in cur_norms:
                lbl = f"✅ {rname}"
            elif rn in other_norms:
                lbl = f"🔒 {rname}"
            else:
                lbl = f"⬜ {rname}"
            pair.append(InlineKeyboardButton(lbl, callback_data=f"adm:reg_tog:{target_id}:{idx}:{page}"))
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("⬅️ Önceki", callback_data=f"adm:regions:{target_id}:{page - 1}"))
        if end < len(pool):
            nav.append(InlineKeyboardButton("Sonraki ➡️", callback_data=f"adm:regions:{target_id}:{page + 1}"))
        if nav:
            rows.append(nav)
        rows.append([InlineKeyboardButton("✅ Kaydet / Danışmana Dön", callback_data=f"adm:agent:{target_id}")])
        ag = db.get_agent(target_id)
        await query.edit_message_text(
            f"📍 <b>{ag['full_name'] if ag else target_id} — Bölge Seçimi</b>\n"
            "<i>✅ Seçili | 🔒 Başka danışmanda | ⬜ Boşta</i>",
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("adm:regions_clear:"):
        if not db.is_admin(query.from_user.id):
            return
        target_id = int(data.split(":")[2])
        db.set_agent_regions(target_id, [])
        await query.edit_message_text(
            "🧹 Danışmanın atanmış bölgeleri temizlendi.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Danışmana Dön", callback_data=f"adm:agent:{target_id}")]]),
        )
        return

    if data.startswith("adm:approve:") or data.startswith("adm:revoke:"):
        if not db.is_admin(query.from_user.id):
            return
        _, action, target_s = data.split(":")
        target_id = int(target_s)
        new_status = "approved" if action == "approve" else "revoked"
        db.set_agent_status(target_id, new_status)
        try:
            if new_status == "approved":
                invite_lines: List[str] = []
                if settings.raw_archive_channel_id:
                    try:
                        inv = await context.bot.create_chat_invite_link(chat_id=settings.raw_archive_channel_id)
                        invite_lines.append(f"• 📥 Ham Medya Arşivi: {inv.invite_link}")
                    except Exception as exc:
                        logger.warning("Ham arşiv davet linki oluşturulamadı: %s", exc)
                if settings.processed_archive_channel_id:
                    try:
                        inv = await context.bot.create_chat_invite_link(chat_id=settings.processed_archive_channel_id)
                        invite_lines.append(f"• ✨ Hazır İçerik & Reels: {inv.invite_link}")
                    except Exception as exc:
                        logger.warning("Hazır içerik davet linki oluşturulamadı: %s", exc)
                if settings.review_channel_id:
                    try:
                        inv = await context.bot.create_chat_invite_link(chat_id=settings.review_channel_id)
                        invite_lines.append(f"• 🔍 İlan İnceleme Kanalı: {inv.invite_link}")
                    except Exception as exc:
                        logger.warning("İnceleme kanalı davet linki oluşturulamadı: %s", exc)
                inv_block = (
                    "\n\n<b>Arşiv Kanallarımıza Katılın:</b>\n" + "\n".join(invite_lines)
                    if invite_lines
                    else ""
                )
                await context.bot.send_message(
                    chat_id=target_id,
                    text=(
                        f"✅ <b>{settings.office_name}</b> danışman kaydınız onaylandı! "
                        f"/start yazarak panele erişebilirsiniz.{inv_block}"
                    ),
                    parse_mode=ParseMode.HTML,
                )
            else:
                await context.bot.send_message(
                    chat_id=target_id,
                    text="⛔ Ofis botu erişiminiz yönetici tarafından kapatılmıştır.",
                )
        except Exception:
            pass
        await query.edit_message_text(
            f"✅ Kullanıcı (<code>{target_id}</code>) durumu: <b>{'Onaylandı' if new_status == 'approved' else 'Yetki Kapatıldı'}</b>",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Danışman Yönetimi", callback_data="menu:agents")]]),
            parse_mode=ParseMode.HTML,
        )
        return

    # -------------------- VERİTABANI YEDEĞİ --------------------
    if data == "menu:backup_db":
        if not DB_PATH.exists():
            return
        caption = f"💾 <b>{settings.office_name} Veritabanı Yedeği (emlak.db)</b>"
        with open(DB_PATH, "rb") as f_db:
            await context.bot.send_document(
                chat_id=query.message.chat_id,
                document=f_db,
                filename="emlak.db",
                caption=caption,
                parse_mode=ParseMode.HTML,
            )
        if settings.raw_archive_channel_id:
            try:
                with open(DB_PATH, "rb") as f_db2:
                    await context.bot.send_document(
                        chat_id=settings.raw_archive_channel_id,
                        document=f_db2,
                        filename="emlak.db",
                        caption=f"{caption} (Otomatik Arşiv)",
                        parse_mode=ParseMode.HTML,
                    )
            except Exception as exc:
                logger.warning("DB arşive atılamadı: %s", exc)
        return

    if data == "menu:stats":
        st = db.get_stats()
        raw_ch = f"✅ Bağlı (<code>{settings.raw_archive_channel_id}</code>)" if settings.raw_archive_channel_id else "⚪ Bağlı değil (kanalda <code>/ham_arsiv</code> yazın)"
        proc_ch = f"✅ Bağlı (<code>{settings.processed_archive_channel_id}</code>)" if settings.processed_archive_channel_id else "⚪ Bağlı değil (kanalda <code>/islenmis_arsiv</code> yazın)"
        pending_dels = db.list_pending_delete_requests() if db.is_admin(query.from_user.id) else []
        text = (
            f"📊 <b>{settings.office_name} — Özet</b>\n\n"
            f"🟢 Aktif Portföy: <b>{st['active_properties']}</b> (Toplam: {st['total_properties']})\n"
            f"🎯 Açık Müşteri Talebi: <b>{st['active_requests']}</b>\n"
            f"🤝 Açık Satıcı / Kiralayan Başvurusu: <b>{st['seller_leads']}</b>\n"
            f"📞 Açık FSBO / Takip Kaydı: <b>{st['fsbo_open']}</b>\n"
        )
        if db.is_admin(query.from_user.id):
            text += f"🗑 Bekleyen Silme Talebi: <b>{len(pending_dels)}</b>\n"
        text += (
            f"\n📥 Ham Medya Arşivi: {raw_ch}\n"
            f"✨ İşlenmiş İçerik Arşivi: {proc_ch}"
        )
        kb_rows = [
            [InlineKeyboardButton("🤝 Satıcı Başvurularını Gör", callback_data="menu:seller_leads")],
        ]
        if db.is_admin(query.from_user.id) and pending_dels:
            kb_rows.append(
                [InlineKeyboardButton(f"🗑 Silme Taleplerini Gör ({len(pending_dels)})", callback_data="menu:del_reqs")]
            )
        kb_rows.extend(
            [
                [InlineKeyboardButton("💾 Veritabanını Telegram'a Yedekle", callback_data="menu:backup_db")],
                [InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home")],
            ]
        )
        await _safe_edit_or_send(query, text, context=context, reply_markup=InlineKeyboardMarkup(kb_rows), parse_mode=ParseMode.HTML)
        return

    if data == "menu:del_reqs":
        if not db.is_admin(query.from_user.id):
            return
        reqs = db.list_pending_delete_requests()
        if not reqs:
            await _safe_edit_or_send(
                query,
                "✅ Bekleyen portföy silme talebi yok.",
                context=context,
                reply_markup=_main_menu_keyboard(query.from_user.id),
            )
            return
        rows = [
            [
                InlineKeyboardButton(
                    f"🗑 {r['property_code']} — {r['reason'] or 'Sebep yok'}",
                    callback_data=f"delreq:view:{r['id']}",
                )
            ]
            for r in reqs
        ]
        rows.append([InlineKeyboardButton("⬅️ Ofis Özeti", callback_data="menu:stats")])
        await _safe_edit_or_send(
            query,
            f"🗑 <b>Bekleyen Silme Talepleri ({len(reqs)})</b>\nİncelemek için seçin:",
            context=context,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("delreq:view:"):
        if not db.is_admin(query.from_user.id):
            return
        req_id = int(data.split(":")[2])
        req = db.get_delete_request(req_id)
        if not req or req["status"] != "pending":
            await _safe_edit_or_send(
                query,
                "Bu silme talebi zaten sonuçlandırılmış.",
                context=context,
                reply_markup=_main_menu_keyboard(query.from_user.id),
            )
            return
        ag = db.get_agent(int(req["requested_by"]))
        requester = ag["full_name"] if ag else str(req["requested_by"])
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Onayla ve Kalıcı Sil", callback_data=f"delreq:approve:{req_id}")],
                [
                    InlineKeyboardButton("⚪ Silme, Pasife Al", callback_data=f"delreq:passive:{req_id}"),
                    InlineKeyboardButton("❌ Talebi Reddet", callback_data=f"delreq:reject:{req_id}"),
                ],
                [InlineKeyboardButton("⬅️ Silme Talepleri", callback_data="menu:del_reqs")],
            ]
        )
        await _safe_edit_or_send(
            query,
            f"🗑 <b>PORTFÖY SİLME TALEBİ #{req_id}</b>\n\n"
            f"🏠 <b>{req['property_code']}</b> — {req['property_title']}\n"
            f"👤 Talep Eden: {requester}\n"
            f"📝 Sebep: <b>{req['reason'] or '-'}</b>",
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("prop:view:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            await _safe_edit_or_send(query, "Portföy bulunamadı.", context=context, reply_markup=_main_menu_keyboard(query.from_user.id))
            return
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
        return

    # -------------------- ADMİN ONAYLI PORTFÖY SİLME --------------------
    if data.startswith("prop:del_confirm:"):
        if not db.is_admin(query.from_user.id):
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="⛔ Portföyü sadece yönetici (Admin) kalıcı olarak silebilir.",
            )
            return
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            await _safe_edit_or_send(query, "Portföy bulunamadı.", context=context, reply_markup=_main_menu_keyboard(query.from_user.id))
            return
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
        return

    if data.startswith("prop:del_exec:"):
        if not db.is_admin(query.from_user.id):
            return
        prop_id = int(data.split(":")[2])
        deleted = db.delete_property(prop_id)
        if not deleted:
            await _safe_edit_or_send(query, "Portföy zaten silinmiş.", context=context, reply_markup=_main_menu_keyboard(query.from_user.id))
            return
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
        return

    if data.startswith("prop:del_req:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return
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
        return

    if data.startswith("delreq:send:"):
        _, _, prop_id_s, reason = data.split(":", 3)
        prop_id = int(prop_id_s)
        prop = db.get_property(prop_id)
        if not prop:
            await _safe_edit_or_send(query, "Portföy bulunamadı.", context=context, reply_markup=_main_menu_keyboard(query.from_user.id))
            return
        req = db.add_delete_request(
            property_id=prop_id,
            property_code=prop["code"],
            property_title=prop["title"],
            requested_by=query.from_user.id,
            reason=reason,
        )
        ag = db.get_agent(query.from_user.id)
        requester = ag["full_name"] if ag else query.from_user.full_name
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Onayla ve Kalıcı Sil", callback_data=f"delreq:approve:{req['id']}")],
                [
                    InlineKeyboardButton("⚪ Silme, Pasife Al", callback_data=f"delreq:passive:{req['id']}"),
                    InlineKeyboardButton("❌ Talebi Reddet", callback_data=f"delreq:reject:{req['id']}"),
                ],
            ]
        )
        await notify_admins(
            context.bot,
            f"🗑 <b>PORTFÖY SİLME TALEBİ #{req['id']}</b>\n\n"
            f"🏠 <b>{prop['code']}</b> — {prop['title']}\n"
            f"👤 Talep Eden: {requester}\n"
            f"📝 Sebep: <b>{reason}</b>",
            reply_markup=kb,
        )
        await _safe_edit_or_send(
            query,
            f"✅ <b>{prop['code']}</b> için silme talebiniz (<i>{reason}</i>) yönetici onayına gönderildi.",
            context=context,
            reply_markup=_property_actions_keyboard(prop_id, query.from_user.id),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("delreq:approve:") or data.startswith("delreq:passive:") or data.startswith("delreq:reject:"):
        if not db.is_admin(query.from_user.id):
            return
        _, action, req_id_s = data.split(":")
        req_id = int(req_id_s)
        req = db.get_delete_request(req_id)
        if not req or req["status"] != "pending":
            await _safe_edit_or_send(query, "ℹ️ Bu silme talebi daha önce sonuçlandırılmış.", context=context)
            return

        if action == "approve":
            deleted = db.delete_property(req["property_id"])
            db.resolve_delete_request(req_id, "approved")
            if deleted:
                prop_dir = MEDIA_DIR / deleted["code"]
                if prop_dir.exists():
                    shutil.rmtree(prop_dir, ignore_errors=True)
            admin_msg = f"✅ <b>{req['property_code']}</b> silme talebi onaylandı ve portföy kalıcı olarak silindi."
            user_msg = f"✅ <b>{req['property_code']}</b> için gönderdiğiniz silme talebi yönetici tarafından onaylandı ve portföy silindi."
        elif action == "passive":
            db.update_property_status(req["property_id"], "pasif")
            db.resolve_delete_request(req_id, "passived")
            admin_msg = f"⚪ <b>{req['property_code']}</b> silinmedi, <b>pasife alındı</b>."
            user_msg = f"⚪ <b>{req['property_code']}</b> silinmek yerine yönetici tarafından <b>pasife alındı</b>."
        else:
            db.resolve_delete_request(req_id, "rejected")
            admin_msg = f"❌ <b>{req['property_code']}</b> silme talebi reddedildi."
            user_msg = f"❌ <b>{req['property_code']}</b> için gönderdiğiniz silme talebi yönetici tarafından reddedildi."

        try:
            await context.bot.send_message(
                chat_id=int(req["requested_by"]),
                text=user_msg,
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

        await _safe_edit_or_send(
            query,
            admin_msg,
            context=context,
            reply_markup=_main_menu_keyboard(query.from_user.id),
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("prop:texts:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return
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
        return

    if data.startswith("prop:pub_menu:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return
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
        return

    if data.startswith("prop:pub_do:"):
        _, _, pid_s, plat = data.split(":")
        prop_id = int(pid_s)
        prop = db.get_property(prop_id)
        if not prop:
            return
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
        return

    if data == "menu:photo_tasks":
        tasks = db.list_photo_tasks(query.from_user.id)
        if not tasks:
            await _safe_edit_or_send(
                query,
                "✅ Bekleyen fotoğraf ekleme görevi yok!",
                context=context,
                reply_markup=_main_menu_keyboard(query.from_user.id),
            )
            return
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
        return

    # -------------------- TASARIM STÜDYOSU (STORY / POST / KARUSEL / SATILDI) --------------------
    if data.startswith("prop:images:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return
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
            return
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
        return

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
            return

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
        return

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
            return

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
        return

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
            return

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
        return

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
        return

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
        return

    # -------------------- MEDYA YÖNETİCİSİ & DÜZENLEME MENÜSÜ --------------------
    if data.startswith("prop:media_mgr:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        media = db.get_property_media(prop_id)
        if not prop:
            return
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
        return

    if data.startswith("mm:item:"):
        _, _, prop_id_s, mid_s = data.split(":")
        prop_id, mid = int(prop_id_s), int(mid_s)
        item = db.get_media_item(mid)
        if not item:
            await _safe_edit_or_send(query, "Medya bulunamadı.", context=context)
            return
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
        return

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
        return

    if data.startswith("mm:del:"):
        _, _, prop_id_s, mid_s = data.split(":")
        prop_id, mid = int(prop_id_s), int(mid_s)
        db.delete_media(mid)
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text="🗑 Medya portföyden silindi.",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ Medya Yönetimine Dön", callback_data=f"prop:media_mgr:{prop_id}")]]
            ),
        )
        return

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
            text="🏷 Bu kare için yeni oda etiketini seçin:",
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if data.startswith("mm:tag_set:"):
        _, _, prop_id_s, mid_s, tag_idx_s = data.split(":")
        prop_id, mid, tag_idx = int(prop_id_s), int(mid_s), int(tag_idx_s)
        new_tag = QUICK_ROOM_TAGS[tag_idx] if 0 <= tag_idx < len(QUICK_ROOM_TAGS) else "Genel"
        db.update_media_room(mid, new_tag)
        await query.edit_message_text(
            f"✅ Oda etiketi <b>{new_tag}</b> olarak güncellendi!",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅️ Medya Yönetimine Dön", callback_data=f"prop:media_mgr:{prop_id}")]]
            ),
            parse_mode=ParseMode.HTML,
        )
        return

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
        return

    # -------------------- REELS STÜDYOSU --------------------
    if data.startswith("rtheme:"):
        _, prop_id_s, new_theme = data.split(":")
        prop_id = int(prop_id_s)
        context.user_data["reels_theme"] = new_theme
        data = f"prop:reels:{prop_id}"

    if data.startswith("prop:reels:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return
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
            return
        active_theme = context.user_data.get("reels_theme", DEFAULT_THEME)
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
                [InlineKeyboardButton("🎯 Fotoğraf Seç & Sırala", callback_data=f"rpick:open:{prop_id}")],
                [InlineKeyboardButton("📹 Özel Fotoğraf / Ham Video At", callback_data=f"creels:start:{prop_id}")],
                [InlineKeyboardButton("⚡ Hızlı Reels (WC/Kiler Hariç)", callback_data=f"rquick:{prop_id}")],
                [InlineKeyboardButton("⬅️ Portföye Dön", callback_data=f"prop:view:{prop_id}")],
            ]
        )
        theme_name = THEMES.get(active_theme, THEMES[DEFAULT_THEME])["name"]
        await _safe_edit_or_send(
            query,
            f"🎬 <b>{prop['code']} — Reels Stüdyosu</b>\n"
            f"Aktif Tema: <b>{theme_name}</b>\n\n"
            "• Yeni sinematik kurgu: <b>Intro Kapak → Temiz Oda Kareleri → Marka Outro</b> (yumuşak geçişli).\n"
            "• <b>Fotoğraf Seç & Sırala:</b> Sadece istediğiniz kareleri, istediğiniz sırayla seçin.\n"
            "• <b>Hızlı Reels:</b> WC ve Kiler'i otomatik hariç tutar.",
            context=context,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
        return

    if data.startswith("rpick:open:"):
        prop_id = int(data.split(":")[2])
        media = db.get_property_media(prop_id)
        photos = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        if not photos:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text="⚠️ Bu portföyde kayıtlı fotoğraf yok. '📹 Özel Fotoğraf / Ham Video At' seçeneğini kullanabilirsiniz.",
            )
            return
        context.user_data[f"rpick_{prop_id}"] = []
        await query.edit_message_text(
            "🎯 <b>Reels Fotoğraf Seçimi & Sıralama</b>\n\n"
            "Videoda görünmesini istediğiniz kareleri <b>istediğiniz sırayla</b> tıklayın (1️⃣, 2️⃣, 3️⃣...):",
            reply_markup=_reels_picker_keyboard(prop_id, photos, []),
            parse_mode=ParseMode.HTML,
        )
        return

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
        await query.edit_message_reply_markup(reply_markup=_reels_picker_keyboard(prop_id, photos, selected))
        return

    if data.startswith("rpick:clear:"):
        prop_id = int(data.split(":")[2])
        context.user_data[f"rpick_{prop_id}"] = []
        media = db.get_property_media(prop_id)
        photos = [m for m in media if m["media_type"] == "photo" and has_media_source(m)]
        await query.edit_message_reply_markup(reply_markup=_reels_picker_keyboard(prop_id, photos, []))
        return

    if data.startswith("rpick:go:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        selected_ids: List[int] = context.user_data.get(f"rpick_{prop_id}", [])
        if not prop or not selected_ids:
            return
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
            reels_path = await asyncio.to_thread(generate_reels_from_photos, prop, items, theme=reels_theme)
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
        return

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
            return

        status_msg = await context.bot.send_message(
            chat_id=query.message.chat_id,
            text="🎬 Hızlı Reels hazırlanıyor... (10-25 saniye sürebilir)",
        )
        tmp_dir = None
        reels_path = None
        try:
            reels_theme = context.user_data.get("reels_theme", DEFAULT_THEME)
            if videos:
                tmp_dir, dl_items = await download_media_to_temp(context.bot, [videos[0]])
                if not dl_items:
                    raise RuntimeError("Video Telegram'dan indirilemedi.")
                reels_path = await asyncio.to_thread(generate_reels_from_video, prop, dl_items[0][1], theme=reels_theme)
            else:
                tmp_dir, dl_items = await download_media_to_temp(context.bot, photo_rows[:9])
                if not dl_items:
                    raise RuntimeError("Fotoğraflar Telegram'dan indirilemedi.")
                items = [(p, r.get("room_label", "")) for r, p in dl_items]
                reels_path = await asyncio.to_thread(generate_reels_from_photos, prop, items, theme=reels_theme)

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
        return

    if data.startswith("prop:matches:"):
        prop_id = int(data.split(":")[2])
        prop = db.get_property(prop_id)
        if not prop:
            return
        matches = db.find_matching_requests(prop)
        if not matches:
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=f"🎯 <b>{prop['code']}</b> için şu an eşleşen müşteri talebi yok.",
                parse_mode=ParseMode.HTML,
            )
            return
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
        return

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
        return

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


# Konum düzenleme ve manuel bölge atama
ASSIGN_REGIONS_TEXT = 99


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


async def handle_quick_url(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Sohbete doğrudan yapıştırılan veya paylaşılan Sahibinden/Hepsiemlak linklerini yakalar."""
    if not update.message or not update.message.text or not update.effective_user:
        return
    uid = update.effective_user.id
    if not _is_authorized(uid):
        return
    txt = update.message.text.strip()
    if txt == "🏠 Ana Menü":
        await cmd_start(update, context)
        return
    if txt == "➕ Portföy Ekle":
        await add_prop_start(update, context)
        return
    if txt == "📋 Portföyler":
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
            f"📋 <b>🟢 Aktif Portföyler ({len(props)})</b>",
            reply_markup=InlineKeyboardMarkup(btns),
            parse_mode=ParseMode.HTML,
        )
        return
    if txt == "🏘 Mahalle FSBO":
        rows = [
            [InlineKeyboardButton("🏘 Mahalle Mahalle Tek Tek Ara (Fotoğraflı)", callback_data="fsbo:nb_list")],
            [InlineKeyboardButton("⏰ Bugün Aranacaklar", callback_data="fsbo:due")],
            [InlineKeyboardButton("📋 Tüm FSBO Kayıtları", callback_data="fsbo:all")],
        ]
        mini_url = _get_mini_app_url(uid)
        if mini_url:
            rows.insert(0, [InlineKeyboardButton("🃏 Mini App: Kaydırmalı FSBO", web_app=WebAppInfo(url=mini_url))])
        kb = InlineKeyboardMarkup(rows)
        if mini_url:
            await update.message.reply_text(
                "📞 <b>FSBO Arama & Mini App</b>\n\n"
                "Aşağıdaki <b>🃏 Mini App: Kaydırmalı FSBO</b> butonuna basarak Telegram içinden Tinder tarzı kartlarla hızlıca arama yapabilirsiniz.",
                reply_markup=kb,
                parse_mode=ParseMode.HTML,
            )
        elif settings.ingest_api_key:
            swipe_url = f"http://34.74.169.214:{settings.ingest_port}/app?key={settings.ingest_api_key}&uid={uid}"
            await update.message.reply_text(
                f"📞 <b>FSBO Arama & Tinder Kart Modu</b>\n\n"
                f"📱 Tarayıcıda kaydırmalı Tinder kartları: {swipe_url}",
                reply_markup=kb,
                parse_mode=ParseMode.HTML,
            )
        else:
            await update.message.reply_text("📞 <b>FSBO Arama</b>", reply_markup=kb, parse_mode=ParseMode.HTML)
        return
    if txt == "🔍 İnceleme":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🏘 Mahalle Mahalle İncele (Fotoğraflı)", callback_data="rev:nb_list")],
                [InlineKeyboardButton("🆕 Yeni İlanlar", callback_data="rev:list:yeni")],
                [InlineKeyboardButton("🏢 Emlak Ofisi Arşivi", callback_data="rev:list:emlak_ofisi")],
            ]
        )
        await update.message.reply_text("🔍 <b>İncelenecek İlanlar</b>", reply_markup=kb, parse_mode=ParseMode.HTML)
        return
    if txt == "📸 Fotoğraf Görevleri":
        tasks = db.list_photo_tasks(uid)
        if not tasks:
            await update.message.reply_text("✅ Bekleyen fotoğraf ekleme görevi yok!", reply_markup=_main_menu_keyboard(uid))
            return
        rows = [
            [InlineKeyboardButton(f"📸 {t['property_code']} — {t['property_title'][:28]}", callback_data=f"prop:view:{t['property_id']}")]
            for t in tasks[:20]
        ]
        await update.message.reply_text(
            f"📸 <b>Fotoğraf Bekleyen Portföyler ({len(tasks)})</b>",
            reply_markup=InlineKeyboardMarkup(rows),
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
    item, created = db.upsert_review_listing(
        {
            "url": norm_url,
            "portal": portal,
            "external_id": ext_id,
            "title": guess_title_from_url(norm_url),
            "added_by": uid,
        }
    )
    tag = "🆕 <b>İncelenecek İlan Eklendi!</b>" if created else "ℹ️ <b>Bu ilan zaten inceleme havuzunda kayıtlı:</b>"
    kb = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🔍 İlan Kartını Aç / İşaretle", callback_data=f"rev:view:{item['id']}")],
            [
                InlineKeyboardButton("👀 Ben İnceliyorum", callback_data=f"rev:claim:{item['id']}"),
                InlineKeyboardButton("⏰ FSBO (+25 Gün)", callback_data=f"rev:to_fsbo:{item['id']}"),
            ],
        ]
    )
    if created and settings.review_channel_id:
        await post_review_item_to_channel(context.bot, item)
    await update.message.reply_text(
        f"{tag}\n\n📌 <b>{item['title']}</b>\n🔗 {item['url']}",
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
            MessageHandler(filters.Regex("^➕ Portföy Ekle$"), add_prop_start),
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
                MessageHandler(filters.PHOTO | filters.VIDEO, add_prop_receive_media),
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
                MessageHandler(filters.PHOTO | filters.VIDEO, custom_reels_receive),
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
                MessageHandler(filters.PHOTO | filters.VIDEO, add_more_media_receive),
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
    app.add_handler(MessageHandler(filters.UpdateType.CHANNEL_POST & filters.TEXT, handle_channel_bind))
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(CommandHandler("publish_stats", cmd_publish_stats))
    app.add_handler(reg_conv)
    app.add_handler(fsbo_conv)
    app.add_handler(add_prop_conv)
    app.add_handler(custom_reels_conv)
    app.add_handler(add_more_media_conv)
    app.add_handler(edit_prop_conv)
    app.add_handler(add_req_conv)
    app.add_handler(search_conv)
    app.add_handler(CallbackQueryHandler(handle_callbacks))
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

    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, handle_quick_url))
    app.add_handler(assign_regions_conv)
    return app


if __name__ == "__main__":
    logger.info("Ofis Botu başlatılıyor...")
    build_office_app().run_polling()
