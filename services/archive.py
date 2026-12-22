from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List

from telegram import Bot, InputMediaPhoto
from telegram.constants import ParseMode

from config import settings
from database import db
from services.formatting import format_price, listing_label

logger = logging.getLogger(__name__)


def _prop_hashtag(code: str) -> str:
    return "#" + code.replace("-", "_")


async def archive_raw_media(
    bot: Bot,
    prop: Dict[str, Any],
    media_id: int,
    media_type: str,
    file_path: Path,
    room_label: str = "",
) -> bool:
    """Ham fotoğraf/videoyu Ham Medya Arşiv Kanalına kaydeder ve mesaj ID'sini DB'ye yazar."""
    channel_id = settings.raw_archive_channel_id
    if not channel_id or not file_path.exists():
        return False

    tag = _prop_hashtag(prop["code"])
    loc = " / ".join(p for p in [prop.get("city", ""), prop.get("district", ""), prop.get("neighborhood", "")] if p)
    caption = (
        f"📥 <b>HAM MEDYA</b> | {tag}\n"
        f"🏷 Oda: <b>{room_label or 'Genel'}</b>\n"
        f"📌 {prop['title']}\n"
        f"📍 {loc}"
    )
    try:
        with open(file_path, "rb") as f:
            if media_type == "video":
                msg = await bot.send_video(
                    chat_id=channel_id,
                    video=f,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    supports_streaming=True,
                )
            else:
                msg = await bot.send_photo(
                    chat_id=channel_id,
                    photo=f,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                )
        db.update_media_archive(media_id, channel_id, msg.message_id)
        return True
    except Exception as exc:
        logger.warning("Ham medya arşiv kanalına gönderilemedi: %s", exc)
        return False


async def archive_processed_media(
    bot: Bot,
    prop: Dict[str, Any],
    content_type: str,
    file_path: Path,
    extra_caption: str = "",
) -> bool:
    """İşlenmiş Story/Post/Reels çıktısını İşlenmiş İçerik Arşiv Kanalına kaydeder."""
    channel_id = settings.processed_archive_channel_id
    if not file_path.exists():
        return False

    archive_chat_id = 0
    archive_msg_id = 0

    if channel_id:
        tag = _prop_hashtag(prop["code"])
        type_title = {"story": "INSTAGRAM STORY (9:16)", "post": "INSTAGRAM POST (4:5)", "reels": "INSTAGRAM REELS / SHORTS"}.get(
            content_type, content_type.upper()
        )
        caption = (
            f"✨ <b>{type_title}</b> | {tag}\n"
            f"🏷 {listing_label(prop['listing_type'])} | 💰 {format_price(prop['price'])}\n"
            f"📌 {prop['title']}"
        )
        if extra_caption:
            caption = f"{caption}\n\n{extra_caption}"[:1000]

        try:
            with open(file_path, "rb") as f:
                if content_type == "reels":
                    msg = await bot.send_video(
                        chat_id=channel_id,
                        video=f,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                        supports_streaming=True,
                    )
                else:
                    msg = await bot.send_photo(
                        chat_id=channel_id,
                        photo=f,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                    )
            archive_chat_id = channel_id
            archive_msg_id = msg.message_id
        except Exception as exc:
            logger.warning("İşlenmiş medya arşiv kanalına gönderilemedi: %s", exc)

    db.add_processed_media(
        property_id=prop["id"],
        content_type=content_type,
        file_path=str(file_path),
        archive_chat_id=archive_chat_id,
        archive_message_id=archive_msg_id,
    )
    return archive_msg_id > 0


async def send_raw_from_archive(bot: Bot, target_chat_id: int, prop_id: int) -> List[int]:
    """Portföyün ham medyalarını albüm (media group) olarak danışmana gönderir; yerel yoksa arşivden kopyalar."""
    media_rows = db.get_property_media(prop_id)
    prop = db.get_property(prop_id)
    prop_code = _prop_hashtag(prop["code"]) if prop else ""
    sent_ids: List[int] = []

    local_photos = [
        m for m in media_rows
        if m["media_type"] == "photo" and Path(m["file_path"]).exists()
    ]
    local_videos = [
        m for m in media_rows
        if m["media_type"] == "video" and Path(m["file_path"]).exists()
    ]
    archive_only = [
        m for m in media_rows
        if not Path(m["file_path"]).exists() and m.get("archive_chat_id") and m.get("archive_message_id")
    ]

    # Fotoğrafları 10'arlı Telegram albümleri halinde gönder (kapak fotoğrafı ilk sırada)
    for start in range(0, len(local_photos), 10):
        chunk = local_photos[start : start + 10]
        if len(chunk) == 1:
            m = chunk[0]
            p = Path(m["file_path"])
            star = " ⭐ Kapak" if m.get("is_cover") else ""
            caption = f"📥 Ham Medya {prop_code} | {m.get('room_label') or 'Genel'}{star}".strip()
            try:
                msg = await bot.send_photo(
                    chat_id=target_chat_id,
                    photo=p.read_bytes(),
                    caption=caption,
                )
                sent_ids.append(msg.message_id)
            except Exception as exc:
                logger.warning("Ham fotoğraf gönderilemedi (id=%s): %s", m["id"], exc)
        else:
            media_group = []
            for idx, m in enumerate(chunk):
                p = Path(m["file_path"])
                cap = None
                if idx == 0:
                    room_tags = []
                    for cm in chunk:
                        rl = cm.get("room_label") or "Genel"
                        if cm.get("is_cover"):
                            rl = f"⭐ {rl} (Kapak)"
                        room_tags.append(rl)
                    cap = f"📥 Ham Medya {prop_code} ({start + 1}-{start + len(chunk)}/{len(local_photos)})\n" + " • ".join(dict.fromkeys(room_tags))
                    cap = cap[:1000]
                media_group.append(InputMediaPhoto(media=p.read_bytes(), caption=cap))
            try:
                msgs = await bot.send_media_group(chat_id=target_chat_id, media=media_group)
                sent_ids.extend(msg.message_id for msg in msgs)
            except Exception as exc:
                logger.warning("Albüm gönderilemedi, tek tek deneniyor: %s", exc)
                for m in chunk:
                    try:
                        p = Path(m["file_path"])
                        star = " ⭐ Kapak" if m.get("is_cover") else ""
                        msg = await bot.send_photo(
                            chat_id=target_chat_id,
                            photo=p.read_bytes(),
                            caption=f"📥 Ham Medya {prop_code} | {m.get('room_label') or 'Genel'}{star}".strip(),
                        )
                        sent_ids.append(msg.message_id)
                    except Exception as inner_exc:
                        logger.warning("Ham fotoğraf gönderilemedi (id=%s): %s", m["id"], inner_exc)

    # Videoları gönder
    for m in local_videos:
        try:
            p = Path(m["file_path"])
            caption = f"🎬 Ham Video {prop_code} | {m.get('room_label') or 'Genel'}".strip()
            msg = await bot.send_video(
                chat_id=target_chat_id,
                video=p.read_bytes(),
                caption=caption,
                supports_streaming=True,
            )
            sent_ids.append(msg.message_id)
        except Exception as exc:
            logger.warning("Ham video gönderilemedi (id=%s): %s", m["id"], exc)

    # Yerel dosyası olmayan ama arşiv kanalında bulunan medyaları kopyala
    for m in archive_only:
        try:
            copied = await bot.copy_message(
                chat_id=target_chat_id,
                from_chat_id=int(m["archive_chat_id"]),
                message_id=int(m["archive_message_id"]),
            )
            sent_ids.append(copied.message_id)
        except Exception as exc:
            logger.warning("Arşivden medya yönlendirilemedi (id=%s): %s", m["id"], exc)

    return sent_ids


async def send_processed_from_archive(bot: Bot, target_chat_id: int, prop_id: int) -> List[int]:
    """Portföyün daha önce üretilmiş Story/Post/Reels içeriklerini arşivden anında yönlendirir."""
    rows = db.get_processed_media(prop_id)
    sent_ids: List[int] = []

    for r in rows[:10]:
        try:
            if r.get("archive_chat_id") and r.get("archive_message_id"):
                copied = await bot.copy_message(
                    chat_id=target_chat_id,
                    from_chat_id=int(r["archive_chat_id"]),
                    message_id=int(r["archive_message_id"]),
                )
                sent_ids.append(copied.message_id)
                continue

            p = Path(r.get("file_path") or "")
            if not p.exists():
                continue
            with open(p, "rb") as f:
                if r["content_type"] == "reels":
                    msg = await bot.send_video(chat_id=target_chat_id, video=f, supports_streaming=True)
                else:
                    msg = await bot.send_photo(chat_id=target_chat_id, photo=f)
                sent_ids.append(msg.message_id)
        except Exception as exc:
            logger.warning("İşlenmiş medya yönlendirilemedi (id=%s): %s", r["id"], exc)
    return sent_ids
