from __future__ import annotations

import logging
from typing import Any, Dict, List

import httpx

from config import settings
from database import db
from services.content_generator import generate_social_pack

logger = logging.getLogger(__name__)


def publish_instagram(image_url: str, caption: str) -> Dict[str, Any]:
    if not settings.ig_user_id or not settings.ig_access_token:
        raise RuntimeError("IG_USER_ID veya IG_ACCESS_TOKEN ayarlı değil.")
    if not image_url or not image_url.startswith("http"):
        raise RuntimeError("Instagram için herkese açık (https) kapak fotoğrafı gerekli.")
    with httpx.Client(timeout=30) as client:
        r = client.post(
            f"https://graph.facebook.com/v19.0/{settings.ig_user_id}/media",
            data={
                "image_url": image_url,
                "caption": caption[:2200],
                "access_token": settings.ig_access_token,
            },
        ).json()
        if "id" not in r:
            raise RuntimeError(f"IG container hatası: {r}")
        pub = client.post(
            f"https://graph.facebook.com/v19.0/{settings.ig_user_id}/media_publish",
            data={
                "creation_id": r["id"],
                "access_token": settings.ig_access_token,
            },
        ).json()
        if "id" not in pub:
            raise RuntimeError(f"IG publish hatası: {pub}")
        return pub


def publish_facebook(image_url: str, message: str) -> Dict[str, Any]:
    if not settings.fb_page_id or not settings.fb_page_token:
        raise RuntimeError("FB_PAGE_ID veya FB_PAGE_TOKEN ayarlı değil.")
    with httpx.Client(timeout=30) as client:
        if image_url and image_url.startswith("http"):
            endpoint = f"https://graph.facebook.com/v19.0/{settings.fb_page_id}/photos"
            data = {"url": image_url, "message": message, "access_token": settings.fb_page_token}
        else:
            endpoint = f"https://graph.facebook.com/v19.0/{settings.fb_page_id}/feed"
            data = {"message": message, "access_token": settings.fb_page_token}
        res = client.post(endpoint, data=data).json()
        if "error" in res:
            raise RuntimeError(f"Facebook hatası: {res['error']}")
        return res


def publish_tiktok(photo_urls: List[str], title: str) -> Dict[str, Any]:
    if not settings.tiktok_access_token:
        raise RuntimeError("TIKTOK_ACCESS_TOKEN ayarlı değil.")
    clean_urls = [u for u in photo_urls if u.startswith("http")][:10]
    if not clean_urls:
        raise RuntimeError("TikTok için herkese açık fotoğraf URL'si gerekli.")
    with httpx.Client(timeout=30) as client:
        res = client.post(
            "https://open.tiktokapis.com/v2/post/publish/content/init/",
            headers={"Authorization": f"Bearer {settings.tiktok_access_token}"},
            json={
                "post_mode": "DIRECT_POST",
                "media_type": "PHOTO",
                "photo_images": clean_urls,
                "post_title": title[:150],
            },
        ).json()
        err = res.get("error") or {}
        if err.get("code") and err.get("code") != "ok":
            raise RuntimeError(f"TikTok hatası: {res}")
        return res


def enqueue_listing_publish(prop: Dict[str, Any], platforms: List[str] | None = None) -> List[Dict[str, Any]]:
    """Portföyü hemen göndermek yerine DB yayın kuyruğuna ekler."""
    targets = platforms or ["instagram", "facebook", "tiktok", "whatsapp"]
    return db.enqueue_publish(int(prop["id"]), targets)
