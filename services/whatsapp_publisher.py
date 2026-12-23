from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import httpx

from config import settings
from database import db

logger = logging.getLogger(__name__)

# UYARI: WAHA resmi olmayan bir WhatsApp API köprüsüdür; aşırı veya izinsiz toplu gönderimler
# numaranın banlanma riskini taşır. Bu yüzden yalnızca kendi kanalımıza (@newsletter) ve
# DB üzerinden günde en fazla DAILY_LIMIT (50) gönderi olacak şekilde sınırlandırılmıştır.
DAILY_LIMIT = 50


def _assert_daily_limit() -> None:
    sent_today = db.count_whatsapp_sent_today()
    if sent_today >= DAILY_LIMIT:
        raise RuntimeError(f"Günlük WhatsApp kanal limiti ({DAILY_LIMIT}) doldu.")


def send_to_channel(text: str, image_url: Optional[str] = None) -> Dict[str, Any]:
    """Kendi WhatsApp kanalına (@newsletter) metin veya fotoğraflı duyuru gönderir."""
    if not settings.waha_url or not settings.whatsapp_channel_id:
        raise RuntimeError("WAHA_URL veya WHATSAPP_CHANNEL_ID ayarlı değil.")
    _assert_daily_limit()

    base = settings.waha_url.rstrip("/")
    headers: Dict[str, str] = {}
    if settings.waha_api_key:
        headers["X-Api-Key"] = settings.waha_api_key

    payload: Dict[str, Any] = {"chatId": settings.whatsapp_channel_id}
    if image_url and image_url.startswith("http"):
        endpoint = f"{base}/api/sendImage"
        payload["caption"] = text[:1024]
        payload["file"] = {"url": image_url}
    else:
        endpoint = f"{base}/api/sendText"
        payload["text"] = text

    with httpx.Client(timeout=30) as client:
        resp = client.post(endpoint, headers=headers, json=payload)
        try:
            data = resp.json()
        except Exception:
            data = {"status": resp.status_code, "raw": resp.text[:400]}
        if resp.status_code >= 400:
            logger.error("WAHA kanal hatası: %s", data)
            raise RuntimeError(f"WAHA hatası: {data}")
        logger.info("WhatsApp kanalına gönderildi: %s", data.get("id", "?"))
        return data
