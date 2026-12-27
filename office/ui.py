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


def _lang_for(user_id: int) -> str:
    return db.get_agent_lang(user_id) if user_id else "tr"


def _kb_for(user_id: int, markup):
    return localize_kb(markup, _lang_for(user_id))


def _cancel_kb(user_id: int = 0, lang: str = "") -> InlineKeyboardMarkup:
    use_lang = lang or _lang_for(user_id)
    return localize_kb(
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("⬅️ Geri Dön", callback_data="wiz:back"),
                    InlineKeyboardButton("❌ İptal Et", callback_data="cancel"),
                ]
            ]
        ),
        use_lang,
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
    """Özel kanallarda /ham_arsiv, /islenmis_arsiv, /muzik_kanali ve ses dosyalarını otomatik bağlar/arşivler."""
    post = update.channel_post
    if not post:
        return
    chat_id = post.chat_id
    media_obj = post.audio or post.document
    if media_obj and settings.music_channel_id and chat_id == settings.music_channel_id:
        mime = (getattr(media_obj, "mime_type", None) or "").lower()
        fname = (getattr(media_obj, "file_name", None) or "").lower()
        if post.audio or mime.startswith("audio/") or fname.endswith((".mp3", ".m4a", ".wav", ".ogg", ".aac")):
            raw_title = (
                getattr(media_obj, "title", None)
                or getattr(media_obj, "file_name", None)
                or post.caption
                or f"Parça #{post.message_id}"
            )
            title = str(raw_title).strip()[:80]
            duration = int(getattr(media_obj, "duration", 0) or 0)
            track = db.upsert_music_track(
                title=title,
                telegram_file_id=media_obj.file_id,
                channel_message_id=post.message_id,
                duration=duration,
                added_by=0,
            )
            try:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=f"🎵 <b>Reels kütüphanesine eklendi:</b> <code>{track['title']}</code> (Zero-Disk)",
                    parse_mode=ParseMode.HTML,
                    disable_notification=True,
                )
            except Exception:
                pass
            return
    if not post.text:
        return
    cmd = post.text.strip().lower().split()[0]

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
    elif cmd in ("/inceleme_kanali", "/fsbo_kanali"):
        settings.review_channel_id = chat_id
        update_env_var("REVIEW_CHANNEL_ID", str(chat_id))
        await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"✅ Bu kanal <b>FSBO İlan & Arama Kanalı</b> olarak bağlandı!\n"
                f"Kanal ID: <code>{chat_id}</code>\n\n"
                "Artık Chrome eklentisinden veya sohbetten gelen yeni FSBO ilanları fotoğraflarıyla buraya tek tek düşecek."
            ),
            parse_mode=ParseMode.HTML,
        )
    elif cmd in ("/muzik_kanali", "/reels_muzik"):
        settings.music_channel_id = chat_id
        update_env_var("MUSIC_CHANNEL_ID", str(chat_id))
        db.set_app_setting("music_channel_id", str(chat_id))
        await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"✅ Bu kanal <b>Reels Telifsiz Müzik Arşivi</b> olarak bağlandı! (Zero-Disk)\n"
                f"Kanal ID: <code>{chat_id}</code>\n\n"
                "Buraya atılan tüm MP3 / Ses dosyaları sunucuda yer kaplamadan otomatik Reels stüdyosu kütüphanesine eklenir."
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
        rows.append([KeyboardButton("🚀 Ofis Paneli (Mini App)", web_app=WebAppInfo(url=mini_url))])
    rows.extend(
        [
            ["➕ Portföy Ekle", "📋 Portföyler", "📞 FSBO"],
            ["📸 Foto Görevleri", "🏠 Ana Menü"],
        ]
    )
    return _kb_for(
        user_id,
        ReplyKeyboardMarkup(
            rows,
            resize_keyboard=True,
            is_persistent=True,
        ),
    )


def _main_menu_keyboard(user_id: int = 0) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    mini_url = _get_mini_app_url(user_id) if user_id else ""
    if mini_url:
        rows.append([InlineKeyboardButton("🚀 Ofis Paneli (Mini App)", web_app=WebAppInfo(url=mini_url))])
    rows.extend(
        [
            [
                InlineKeyboardButton("➕ Portföy Ekle", callback_data="menu:add_prop"),
                InlineKeyboardButton("📋 Portföyler", callback_data="menu:list_props:aktif"),
            ],
            [
                InlineKeyboardButton("🔍 Portföy Ara", callback_data="menu:search"),
                InlineKeyboardButton("📞 FSBO Arama", callback_data="menu:fsbo"),
            ],
            [
                InlineKeyboardButton("🎯 Müşteri Talepleri", callback_data="menu:list_reqs"),
                InlineKeyboardButton("🤝 Satıcı Başvuruları", callback_data="menu:seller_leads"),
            ],
            [
                InlineKeyboardButton("📸 Foto Görevleri", callback_data="menu:photo_tasks"),
                InlineKeyboardButton("📊 Ofis Özeti", callback_data="menu:stats"),
            ],
        ]
    )
    if user_id and db.is_admin(user_id):
        rows.append(
            [
                InlineKeyboardButton("👥 Danışmanlar", callback_data="menu:agents"),
                InlineKeyboardButton("🧹 Sohbeti Temizle", callback_data="menu:clear_chat"),
            ]
        )
    else:
        rows.append([InlineKeyboardButton("🧹 Sohbeti Temizle", callback_data="menu:clear_chat")])
    return _kb_for(user_id, InlineKeyboardMarkup(rows))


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
    lang: str = "tr",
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
    return localize_kb(InlineKeyboardMarkup(rows), lang)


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
    uid = query.from_user.id if (query and query.from_user) else 0
    loc_markup = _kb_for(uid, reply_markup) if reply_markup is not None else None
    msg = query.message
    if msg and (msg.photo or msg.video or msg.document):
        sent = await msg.reply_text(text, reply_markup=loc_markup, parse_mode=parse_mode)
        if context is not None:
            _track_msg(context, sent.message_id)
    else:
        await query.edit_message_text(text, reply_markup=loc_markup, parse_mode=parse_mode)


def _property_actions_keyboard(prop_id: int, user_id: int = 0) -> InlineKeyboardMarkup:
    del_btn = (
        InlineKeyboardButton("🗑 Portföyü Sil", callback_data=f"prop:del_confirm:{prop_id}")
        if (user_id and db.is_admin(user_id))
        else InlineKeyboardButton("🗑 Silme Talebi", callback_data=f"prop:del_req:{prop_id}")
    )
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📝 Metinler", callback_data=f"prop:texts:{prop_id}"),
                InlineKeyboardButton("📣 Yayın Kuyruğu", callback_data=f"prop:pub_menu:{prop_id}"),
            ],
            [
                InlineKeyboardButton("🎨 Tasarım (Story/Post)", callback_data=f"prop:images:{prop_id}"),
                InlineKeyboardButton("🎬 Reels Stüdyo", callback_data=f"prop:reels:{prop_id}"),
            ],
            [
                InlineKeyboardButton("📦 Ham Arşiv", callback_data=f"prop:get_raw:{prop_id}"),
                InlineKeyboardButton("✨ Hazır Arşiv", callback_data=f"prop:get_proc:{prop_id}"),
            ],
            [
                InlineKeyboardButton("🖼 Medya Yönet", callback_data=f"prop:media_mgr:{prop_id}"),
                InlineKeyboardButton("✏️ Düzenle", callback_data=f"prop:edit_menu:{prop_id}"),
            ],
            [
                InlineKeyboardButton("🎯 Eşleşenler", callback_data=f"prop:matches:{prop_id}"),
                InlineKeyboardButton("🔄 Durum", callback_data=f"prop:status_menu:{prop_id}"),
            ],
            [del_btn],
            [
                InlineKeyboardButton("⬅️ Ana Menü", callback_data="menu:home"),
                InlineKeyboardButton("🧹 Temizle", callback_data="menu:clear_chat"),
            ],
        ]
    )
    return _kb_for(user_id, kb)


def _survey_keyboard(selected: List[str], prop_type: str = "Daire", lang: str = "tr") -> InlineKeyboardMarkup:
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
    return localize_kb(InlineKeyboardMarkup(rows), lang)


def _room_controls_keyboard(room_idx: int, total_rooms: int, total_saved: int, lang: str = "tr") -> InlineKeyboardMarkup:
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
    return localize_kb(InlineKeyboardMarkup(rows), lang)


def _reels_picker_keyboard(prop_id: int, photos: List[Dict[str, Any]], selected_ids: List[int], lang: str = "tr") -> InlineKeyboardMarkup:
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
    return localize_kb(InlineKeyboardMarkup(rows), lang)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    lang = _lang_for(user.id)
    if not _is_authorized(user.id):
        ag = db.get_agent(user.id)
        if ag and ag["status"] == "pending":
            msg = ui_t(
                lang,
                "⏳ Danışman kayıt talebiniz yönetici onayı bekliyor. Onaylandığında size bildirim gelecektir.",
                "⏳ Ihre Berater-Registrierung wartet auf die Freigabe durch die Verwaltung.",
            )
            kb = None
        elif ag and ag["status"] == "revoked":
            msg = ui_t(
                lang,
                "⛔ Ofis botu erişiminiz yönetici tarafından kapatılmıştır.",
                "⛔ Ihr Zugang zum Büro-Bot wurde von der Verwaltung gesperrt.",
            )
            kb = None
        else:
            msg = ui_t(
                lang,
                f"🏢 <b>{settings.office_name} — Ofis Danışman Botu</b>\n\n"
                "Bu bot sadece onaylı ofis danışmanlarına açıktır.\n"
                "Ekibimizin bir parçasıysanız aşağıdaki butondan tek seferlik kayıt isteği gönderebilirsiniz:",
                f"🏢 <b>{settings.office_name} — Berater-Bot</b>\n\n"
                "Dieser Bot steht nur freigegebenen Beratern offen.\n"
                "Wenn Sie Teil unseres Teams sind, können Sie unten eine Registrierungsanfrage senden:",
            )
            kb = _kb_for(
                user.id,
                InlineKeyboardMarkup(
                    [[InlineKeyboardButton("📝 Danışman Kaydı Oluştur", callback_data="reg:start")]]
                ),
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

    text = ui_t(
        lang,
        f"🏢 <b>{settings.office_name} — Ofis Danışman Paneli</b>\n\n"
        "• Tüm ofis işlemlerinizi (FSBO, Portföyler, Talepler, Satıcılar, Bölge Öneri, Özet) tek ekranda yönetmek için <b>🚀 Tek Ekran Ofis Paneli (Mini App)</b> veya sol alttaki <b>📱 Mini App</b> butonunu kullanabilirsiniz.\n"
        "• Fotoğraf/Reels stüdyosu ve sohbet içi işlemler için aşağıdaki butonlar da aktiftir.",
        f"🏢 <b>{settings.office_name} — Berater-Panel</b>\n\n"
        "• Nutzen Sie das <b>🚀 Büro-Panel (Mini App)</b> oder unten links <b>📱 Mini App</b> für alle Aufgaben (FSBO, Objekte, Gesuche, Eigentümer, Lagen-Tipp, Übersicht).\n"
        "• Unten stehen außerdem Foto-/Reels-Studio und Direktbefehle bereit.",
    )
    if update.message:
        await update.message.reply_text(
            ui_t(
                lang,
                "📌 Alt menü ve Mini App kısayolu sabitlendi.",
                "📌 Unteres Menü & Mini-App-Verknüpfung fixiert.",
            ),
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
        lang = _lang_for(update.effective_user.id)
        await update.message.reply_text(
            ui_t(
                lang,
                f"Telegram Kullanıcı ID'niz: <code>{update.effective_user.id}</code>\n"
                "Bunu <code>.env</code> dosyasındaki <code>AGENT_IDS</code> alanına ekleyebilirsiniz.",
                f"Ihre Telegram-Benutzer-ID: <code>{update.effective_user.id}</code>\n"
                "Diese ID kann in <code>.env</code> unter <code>AGENT_IDS</code> eingetragen werden.",
            ),
            parse_mode=ParseMode.HTML,
        )


async def cmd_publish_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user or not update.message:
        return
    lang = _lang_for(user.id)
    if not _is_authorized(user.id):
        await update.message.reply_text(
            ui_t(lang, "Bu komutu kullanma yetkiniz yok.", "Sie sind für diesen Befehl nicht berechtigt.")
        )
        return
    st = db.get_publish_stats()
    plat_lines = "\n".join(
        ui_t(
            lang,
            f"• <b>{p.capitalize()}:</b> bekleyen {vals['pending']} | bugün {vals['sent_today']} | 24s hata {vals['failed_24h']}",
            f"• <b>{p.capitalize()}:</b> wartend {vals['pending']} | heute {vals['sent_today']} | 24h Fehler {vals['failed_24h']}",
        )
        for p, vals in st["by_platform"].items()
    )
    await update.message.reply_text(
        ui_t(
            lang,
            "📊 <b>Yayın Kuyruğu Özeti</b>\n\n"
            f"⏳ Bekleyen iş: <b>{st['pending']}</b>\n"
            f"✅ Bugün gönderilen: <b>{st['sent_today']}</b>\n"
            f"❌ Son 24s başarısız: <b>{st['failed_last_24h']}</b>\n"
            f"💬 WhatsApp bugün / kalan kota: <b>{st['whatsapp_today']}</b> / <b>{st['whatsapp_remaining']}</b> (günlük 50)\n\n"
            f"{plat_lines}",
            "📊 <b>Übersicht Publish-Queue</b>\n\n"
            f"⏳ Wartend: <b>{st['pending']}</b>\n"
            f"✅ Heute gesendet: <b>{st['sent_today']}</b>\n"
            f"❌ Fehler (24h): <b>{st['failed_last_24h']}</b>\n"
            f"💬 WhatsApp heute / Restkontingent: <b>{st['whatsapp_today']}</b> / <b>{st['whatsapp_remaining']}</b> (täglich 50)\n\n"
            f"{plat_lines}",
        ),
        parse_mode=ParseMode.HTML,
    )



ASSIGN_REGIONS_TEXT = 99
AUTH_NO_INPUT = 100
MUSIC_UPLOAD = 101


def load_runtime_settings() -> None:
    """Veritabanında kayıtlı kalıcı ofis ayarlarını (.env boşsa) belleğe yükler."""
    try:
        if not settings.office_auth_no:
            val = db.get_app_setting("office_auth_no", "")
            if val:
                settings.office_auth_no = val
        if not settings.music_channel_id:
            val = db.get_app_setting("music_channel_id", "")
            if val and val.lstrip("-").isdigit():
                settings.music_channel_id = int(val)
    except Exception:
        pass


load_runtime_settings()


def format_weekly_report_html(rep: Dict[str, Any], lang: str = "tr") -> str:
    """Haftalık ofis & danışman performans raporunu Telegram HTML metnine çevirir."""
    tot = rep.get("totals") or {}
    advisors = rep.get("advisors") or []
    days = int(rep.get("days") or 7)
    header = ui_t(
        lang,
        f"📈 <b>Haftalık Ofis & Danışman Performans Raporu</b> (Son {days} Gün)\n",
        f"📈 <b>Wöchentlicher Büro- & Beraterbericht</b> (Letzte {days} Tage)\n",
    )
    summary = ui_t(
        lang,
        f"• 📞 FSBO Arama / Aksiyon: <b>{tot.get('fsbo_actions', 0)}</b> "
        f"(🤝 Görüşüldü: <b>{tot.get('contacted', 0)}</b>, 📅 Randevu: <b>{tot.get('appointments', 0)}</b>, 🏢 Emlakçı Elendi: <b>{tot.get('agency_filtered', 0)}</b>)\n"
        f"• 🏠 Yeni Portföy: <b>{tot.get('props_added', 0)}</b> | 🏆 Satış/Kiralama: <b>{tot.get('props_sold', 0)}</b> | 👥 Müşteri Talebi: <b>{tot.get('reqs_added', 0)}</b>\n",
        f"• 📞 FSBO-Aktionen: <b>{tot.get('fsbo_actions', 0)}</b> "
        f"(🤝 Kontaktiert: <b>{tot.get('contacted', 0)}</b>, 📅 Termin: <b>{tot.get('appointments', 0)}</b>, 🏢 Makler gefiltert: <b>{tot.get('agency_filtered', 0)}</b>)\n"
        f"• 🏠 Neue Objekte: <b>{tot.get('props_added', 0)}</b> | 🏆 Vermarktet: <b>{tot.get('props_sold', 0)}</b> | 👥 Gesuche: <b>{tot.get('reqs_added', 0)}</b>\n",
    )
    if not advisors:
        body = "\n<i>" + ui_t(lang, "Son 7 günde kayıtlı danışman aktivitesi yok.", "Keine Berateraktivität in den letzten 7 Tagen.") + "</i>"
    else:
        rows = []
        for a in advisors[:15]:
            rows.append(
                f"👤 <b>{a['full_name']}</b> — 📞 {a.get('fsbo_actions', 0)} "
                f"(🤝 {a.get('contacted', 0)} | 📅 {a.get('appointments', 0)}) • "
                f"🏠 {a.get('props_added', 0)} (🏆 {a.get('props_sold', 0)}) • 👥 {a.get('reqs_added', 0)}"
            )
        body = "\n\n<b>" + ui_t(lang, "Danışman Dağılımı:", "Nach Beratern:") + "</b>\n" + "\n".join(rows)
    return header + "\n" + summary + body


async def cmd_weekly_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user or not update.message:
        return
    lang = _lang_for(user.id)
    if not _is_authorized(user.id):
        await update.message.reply_text(ui_t(lang, "Bu komutu kullanma yetkiniz yok.", "Keine Berechtigung."))
        return
    rep = db.get_weekly_performance(days=7)
    await update.message.reply_text(
        format_weekly_report_html(rep, lang=lang),
        reply_markup=_main_menu_keyboard(user.id),
        parse_mode=ParseMode.HTML,
    )


async def cmd_set_auth_no(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user or not update.message:
        return
    lang = _lang_for(user.id)
    if not db.is_admin(user.id):
        await update.message.reply_text(ui_t(lang, "Bu işlem için yönetici yetkisi gerekir.", "Nur für Administratoren."))
        return
    args_txt = " ".join(context.args).strip() if context.args else ""
    if not args_txt:
        cur = settings.office_auth_no or ui_t(lang, "Tanımlı değil", "Nicht festgelegt")
        await update.message.reply_text(
            ui_t(
                lang,
                f"🪪 Mevcut Taşınmaz Ticareti Yetki Belge No: <code>{cur}</code>\n\n"
                "Değiştirmek için: <code>/yetki_belgesi 4300123</code> yazın veya İstatistikler > Ayarlar menüsünü kullanın.",
                f"🪪 Aktuelle Gewerbeerlaubnis-Nr.: <code>{cur}</code>\n\n"
                "Zum Ändern: <code>/yetki_belgesi 4300123</code> eingeben.",
            ),
            parse_mode=ParseMode.HTML,
        )
        return
    clean_val = "" if args_txt.lower() in ("sil", "temizle", "clear", "-") else args_txt[:40]
    settings.office_auth_no = clean_val
    update_env_var("OFFICE_AUTH_NO", clean_val)
    db.set_app_setting("office_auth_no", clean_val)
    await update.message.reply_text(
        ui_t(
            lang,
            f"✅ Taşınmaz Ticareti Yetki Belge No güncellendi: <b>{clean_val or 'Temizlendi'}</b>",
            f"✅ Gewerbeerlaubnis-Nr. aktualisiert: <b>{clean_val or 'Gelöscht'}</b>",
        ),
        parse_mode=ParseMode.HTML,
    )


async def cancel_conv(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    uid = update.effective_user.id if update.effective_user else 0
    lang = _lang_for(uid)
    for item in context.user_data.get("new_prop_media") or []:
        fp = (item.get("file_path") or "").strip()
        if fp:
            cleanup_paths(Path(fp))
    for key in ("new_prop", "new_prop_media", "survey_keys", "room_queue", "room_idx", "auto_title", "wiz_hist"):
        context.user_data.pop(key, None)
    kb = _main_menu_keyboard(uid) if _is_authorized(uid) else None
    done_txt = ui_t(lang, "İşlem iptal edildi.", "Vorgang abgebrochen.")
    if update.callback_query:
        await update.callback_query.answer(ui_t(lang, "İptal edildi.", "Abgebrochen."))
        await update.callback_query.edit_message_text(done_txt, reply_markup=kb)
    elif update.message:
        await update.message.reply_text(done_txt, reply_markup=kb)
    return ConversationHandler.END


