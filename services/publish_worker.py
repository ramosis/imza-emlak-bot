from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List

from database import db
from services.content_generator import generate_social_pack
from services.ingest_server import build_public_media_url
from services.social_publisher import publish_facebook, publish_instagram, publish_tiktok
from services.whatsapp_publisher import send_to_channel

logger = logging.getLogger(__name__)


def _dispatch_sync(job: Dict[str, Any]) -> str:
    prop = db.get_property(int(job["property_id"]))
    if not prop:
        raise RuntimeError("Portföy bulunamadı")

    media = db.get_property_media(prop["id"])
    photo_urls: List[str] = [
        build_public_media_url(int(m["id"]))
        for m in media
        if m.get("media_type") == "photo"
    ]
    cover_url = photo_urls[0] if photo_urls else ""
    pack = generate_social_pack(prop)
    plat = job["platform"]

    if plat == "instagram":
        res = publish_instagram(cover_url, pack["instagram"])
        return str(res.get("id") or "")
    if plat == "facebook":
        res = publish_facebook(cover_url, pack["instagram"])
        return str(res.get("id") or res.get("post_id") or "")
    if plat == "tiktok":
        res = publish_tiktok(photo_urls, prop["title"])
        return str((res.get("data") or {}).get("publish_id") or "")
    if plat == "whatsapp":
        res = send_to_channel(pack["whatsapp"], cover_url or None)
        return str(res.get("id") or "")
    raise RuntimeError(f"Bilinmeyen platform: {plat}")


async def publish_worker_loop() -> None:
    """Her 30 saniyede bir publish_queue tablosundan bekleyen gönderimleri işler."""
    while True:
        try:
            jobs = db.list_pending_publishes(limit=4)
            loop = asyncio.get_running_loop()
            for job in jobs:
                jid = int(job["id"])
                try:
                    ext_id = await loop.run_in_executor(None, _dispatch_sync, job)
                    db.mark_publish_result(jid, "sent", external_post_id=ext_id)
                except Exception as exc:
                    logger.warning("Yayın kuyruğu hatası (id=%s platform=%s): %s", jid, job["platform"], exc)
                    db.mark_publish_result(jid, "failed", error_msg=str(exc))
                await asyncio.sleep(2)
        except Exception as exc:
            logger.warning("Publish worker döngüsü hatası: %s", exc)
        await asyncio.sleep(30)
