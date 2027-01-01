from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlparse, urlunparse

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.constants import ParseMode

from config import DATA_DIR, settings
from services.formatting import format_price
from services.market_analytics import extract_sqm_info
from services.normalizer import clean_listing_photo_urls, rooms_match, tr_norm

logger = logging.getLogger(__name__)


def _facade_db():
    import services.ingest_server as _facade
    return _facade.db


def _facade_media_dir():
    import services.ingest_server as _facade
    return _facade.MEDIA_DIR


def require_auth(handler: Any, uid_q: int = 0) -> Optional[int]:
    auth_uid = handler._authorize(uid_q)
    if auth_uid is None:
        handler._send_json(401, {"ok": False, "error": "unauthorized"})
        return None
    if auth_uid < 0:
        handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
        return None
    return auth_uid


def _extract_rooms_candidate(it: Dict[str, Any]) -> str:
    for key in ("rooms", "specs_text", "title"):
        raw = str(it.get(key) or "").strip()
        if not raw:
            continue
        low = tr_norm(raw)
        if "studyo" in low or "studio" in low or "1+0" in low or "0+1" in low:
            return "1+0"
        if "5 ve uzeri" in low or "5+" in low:
            return "5+"
        m = re.search(r"(\d+)\s*\+\s*(\d+)", low)
        if m:
            return f"{m.group(1)}+{m.group(2)}"
    return ""


def _item_matches_fsbo_filters(
    it: Dict[str, Any],
    rooms_filter: str = "",
    min_price: int = 0,
    max_price: int = 0,
    min_sqm: int = 0,
    max_sqm: int = 0,
    sqm_mode: str = "net",
) -> bool:
    price = int(it.get("price") or 0)
    if min_price > 0 and (price <= 0 or price < min_price):
        return False
    if max_price > 0 and (price <= 0 or price > max_price):
        return False
    if min_sqm > 0 or max_sqm > 0:
        eff_sqm, _ = extract_sqm_info(it, sqm_mode=sqm_mode, pt=str(it.get("property_type") or ""))
        if eff_sqm <= 0:
            return False
        if min_sqm > 0 and eff_sqm < min_sqm:
            return False
        if max_sqm > 0 and eff_sqm > max_sqm:
            return False
    if rooms_filter:
        cand = _extract_rooms_candidate(it)
        if not rooms_match(cand, rooms_filter):
            return False
    return True


def normalize_listing_url(raw_url: str) -> str:
    u = raw_url.strip()
    if not u:
        return ""
    parsed = urlparse(u)
    return urlunparse((parsed.scheme or "https", parsed.netloc.lower(), parsed.path.rstrip("/"), "", "", ""))


def extract_portal_and_id(url: str) -> tuple[str, str]:
    low = url.lower()
    portal = "sahibinden" if "sahibinden.com" in low else ("hepsiemlak" if "hepsiemlak.com" in low else "diger")
    m = re.search(r"-(\d{7,12})(?:/detay)?$", url.split("?")[0].rstrip("/"))
    if not m:
        m = re.search(r"(\d{7,12})", url.split("?")[0])
    return portal, (m.group(1) if m else "")


def guess_title_from_url(url: str) -> str:
    path = urlparse(url).path.strip("/")
    parts = [p for p in path.split("/") if p and p not in ("ilan", "detay")]
    if not parts:
        return "FSBO İlanı"
    slug = re.sub(r"-\d{7,12}$", "", parts[-1])
    words = [w.capitalize() for w in slug.split("-") if w]
    return " ".join(words)[:110] or "FSBO İlanı"


def build_fsbo_channel_caption(item: Dict[str, Any], badge_line: str = "") -> str:
    price_str = format_price(item["price"]) if item.get("price") else "-"
    seller_badge = f" ({item['seller_type']})" if item.get("seller_type") else ""
    ext_str = f" | No: <code>{item['external_id']}</code>" if item.get("external_id") else ""
    title = item.get("title") or item.get("owner_name") or "FSBO İlanı"
    adv_name = item.get("advertiser_name") or item.get("owner_name") or "-"
    adv_phone = item.get("advertiser_phone") or item.get("phone") or "-"
    loc = item.get("location_text") or item.get("district") or "-"
    url = item.get("listing_url") or item.get("url") or ""
    lines = [
        f"📞 <b>FSBO #{item['id']}</b> ({str(item.get('portal') or 'sahibinden').capitalize()}{ext_str})",
        f"📌 <b>{title}</b>",
        f"💰 Fiyat: <b>{price_str}</b>",
        f"📍 Konum: {loc}",
        f"📐 {item.get('specs_text') or '-'} | 🗓 {item.get('listing_date') or '-'}",
        f"👤 Yayınlayan: <b>{adv_name}</b>{seller_badge}",
        f"📞 Telefon: <code>{adv_phone}</code>",
    ]
    if url:
        lines.append(f"🔗 {url}")
    if badge_line:
        lines.append(f"\n{badge_line}")
    return "\n".join(lines)


build_review_channel_caption = build_fsbo_channel_caption


def build_fsbo_channel_kb(fsbo_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📞 Ara (Bilgileri Önüme Getir)", callback_data=f"chfsbo:call:{fsbo_id}")],
            [
                InlineKeyboardButton("⏰ +25 Gün Takip", callback_data=f"chfsbo:rem25:{fsbo_id}"),
                InlineKeyboardButton("🚫 Olumsuz", callback_data=f"chfsbo:drop:{fsbo_id}"),
            ],
            [InlineKeyboardButton("🏢 Emlak Ofisi Arşivle", callback_data=f"chfsbo:agency:{fsbo_id}")],
        ]
    )


def _get_item_photo_urls(item: Dict[str, Any]) -> List[str]:
    return clean_listing_photo_urls(
        item.get("photo_urls_json") or item.get("photo_urls") or [],
        str(item.get("photo_url") or ""),
        limit=10,
    )


def verify_init_data(init_data: str, bot_token: str) -> Dict[str, Any]:
    """Telegram Mini App initData HMAC-SHA256 imzasını doğrular."""
    if not init_data or not bot_token:
        raise ValueError("missing initData or token")
    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received = parsed.pop("hash", "")
    if not received:
        raise ValueError("missing hash")
    check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        raise ValueError("invalid initData")
    return json.loads(parsed.get("user") or "{}")


def get_public_base_url() -> str:
    """Medya ve Mini App için herkese açık HTTPS kök adresini döndürür."""
    if settings.media_public_base_url:
        return settings.media_public_base_url.rstrip("/")
    tunnel_file = DATA_DIR / "tunnel_url.txt"
    if tunnel_file.exists():
        u = tunnel_file.read_text(encoding="utf-8", errors="ignore").strip().rstrip("/")
        if u.startswith("https://"):
            return u
    log_file = DATA_DIR / "tunnel.log"
    if log_file.exists():
        txt = log_file.read_text(encoding="utf-8", errors="ignore")
        matches = re.findall(r"https://[a-z0-9-]+\.trycloudflare\.com", txt)
        if matches:
            return matches[-1]
    return f"http://34.74.169.214:{settings.ingest_port}"


def build_public_media_url(media_id: int) -> str:
    return f"{get_public_base_url()}/media/prop/{int(media_id)}"


async def post_fsbo_item_to_channel(bot, item: Dict[str, Any]) -> None:
    if not settings.review_channel_id:
        return
    caption = build_fsbo_channel_caption(item)
    kb = build_fsbo_channel_kb(int(item["id"]))
    urls = _get_item_photo_urls(item)
    if len(urls) > 1:
        try:
            group = [InputMediaPhoto(media=u) for u in urls]
            await bot.send_media_group(chat_id=settings.review_channel_id, media=group)
        except Exception as exc:
            logger.debug("Kanal albümü gönderilemedi: %s", exc)
    elif len(urls) == 1:
        try:
            await bot.send_photo(
                chat_id=settings.review_channel_id,
                photo=urls[0],
                caption=caption[:1020],
                reply_markup=kb,
                parse_mode=ParseMode.HTML,
            )
            return
        except Exception as exc:
            logger.debug("Kanal fotoğrafı gönderilemedi (%s), metin olarak gönderiliyor: %s", urls[0], exc)
    try:
        await bot.send_message(
            chat_id=settings.review_channel_id,
            text=caption,
            reply_markup=kb,
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        logger.warning("FSBO kanalına ilan gönderilemedi: %s", exc)


post_review_item_to_channel = post_fsbo_item_to_channel


async def _notify_ingested(
    office_app,
    target_id: int,
    added_items: List[Dict[str, Any]],
    updated_items: List[Dict[str, Any]],
    skipped: int,
) -> None:
    if not office_app:
        return
    if not added_items:
        return

    import services.ingest_server as _facade
    if settings.review_channel_id:
        for item in added_items:
            if not _facade.db.is_agency_item(item):
                await _facade.post_fsbo_item_to_channel(office_app.bot, item)

