from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from telegram import Bot
from telegram.constants import ParseMode

from config import settings
from database import db
from services.formatting import format_price, format_property_card

logger = logging.getLogger(__name__)


async def notify_agents(text: str) -> None:
    """Müşteri botundan gelen talepleri Ofis Botu üzerinden onaylı danışmanlara iletir."""
    if not settings.office_bot_token:
        return
    targets = db.get_approved_agent_ids()
    if not targets:
        return
    bot = Bot(token=settings.office_bot_token)
    async with bot:
        for agent_id in targets:
            try:
                await bot.send_message(chat_id=agent_id, text=text, parse_mode=ParseMode.HTML)
            except Exception as exc:
                logger.warning("Danışmana (%s) bildirim gönderilemedi: %s", agent_id, exc)


async def notify_admins(bot: Bot, text: str, reply_markup: Optional[Any] = None) -> None:
    """Yönetici onay bildirimlerini tüm adminlere gönderir."""
    for admin_id in settings.admin_ids:
        try:
            await bot.send_message(
                chat_id=admin_id,
                text=text,
                reply_markup=reply_markup,
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            logger.warning("Admine (%s) bildirim gönderilemedi: %s", admin_id, exc)


async def notify_matching_customers(prop: Dict[str, Any], matches: List[Dict[str, Any]]) -> int:
    """Yeni portföy eklendiğinde kriteri tutan Müşteri Botu abonelerine anında bildirim yollar."""
    if not settings.customer_bot_token:
        return 0
    customer_targets = [
        m for m in matches if m.get("source") == "customer_bot" and m.get("telegram_user_id")
    ]
    if not customer_targets:
        return 0

    card = (
        "🔔 <b>KRİTERİNİZE UYGUN YENİ PORTFÖY EKLENDİ!</b>\n\n"
        f"{format_property_card(prop, include_owner=False)}\n\n"
        f"📞 Detaylı bilgi için: {settings.office_name} {settings.office_phone}"
    )

    sent = 0
    bot = Bot(token=settings.customer_bot_token)
    async with bot:
        for req in customer_targets:
            try:
                await bot.send_message(
                    chat_id=int(req["telegram_user_id"]),
                    text=card,
                    parse_mode=ParseMode.HTML,
                )
                sent += 1
            except Exception as exc:
                logger.warning("Müşteriye (%s) bildirim gönderilemedi: %s", req["telegram_user_id"], exc)
    return sent


async def notify_price_drop_customers(
    prop: Dict[str, Any], old_price: int, matches: List[Dict[str, Any]]
) -> int:
    """Fiyat düştüğünde kriteri tutan Müşteri Botu abonelerine fırsat bildirimi yollar."""
    if not settings.customer_bot_token:
        return 0
    customer_targets = [
        m for m in matches if m.get("source") == "customer_bot" and m.get("telegram_user_id")
    ]
    if not customer_targets:
        return 0

    currency = prop.get("currency", "TL")
    card = (
        "📉 <b>FİYAT DÜŞTÜ FIRSATI!</b>\n"
        f"<s>{format_price(old_price, currency)}</s> → <b>{format_price(prop['price'], currency)}</b>\n\n"
        f"{format_property_card(prop, include_owner=False)}\n\n"
        f"📞 Detaylı bilgi için: {settings.office_name} {settings.office_phone}"
    )

    sent = 0
    bot = Bot(token=settings.customer_bot_token)
    async with bot:
        for req in customer_targets:
            try:
                await bot.send_message(
                    chat_id=int(req["telegram_user_id"]),
                    text=card,
                    parse_mode=ParseMode.HTML,
                )
                sent += 1
            except Exception as exc:
                logger.warning("Fiyat düşüşü bildirimi (%s) gönderilemedi: %s", req["telegram_user_id"], exc)
    return sent
