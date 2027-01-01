"""
HTTP & Mini App API Sunucusu (Cephe / Yönlendirici).
Rota implementasyonları `services/server/` alt modüllerindedir:
- `services.server.common`: Kimlik doğrulama, URL/filtre yardımcıları, kanal bildirimi
- `services.server.routes_valuation`: `/health`, `/app`, `/harita`, `/mimari`, `/api/valuate`, `/api/market-index`, `/api/pois`
- `services.server.routes_listings`: `/media/prop/*`, `/api/listings*`
- `services.server.routes_fsbo`: `/api/swipe-cards`, `/api/swipe-action`, `/api/fsbo-*`, `/api/missing-detail-links`, `/api/territory-referral`
- `services.server.routes_crm`: `/api/contacts*`, `/api/requests*`, `/api/seller-leads*`, `/api/office-overview`, `/api/publish-stats`
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, urlparse

from config import MEDIA_DIR, settings
from database import db
from services.server.common import (
    _extract_rooms_candidate,
    _get_item_photo_urls,
    _item_matches_fsbo_filters,
    _notify_ingested,
    build_fsbo_channel_caption,
    build_fsbo_channel_kb,
    build_public_media_url,
    build_review_channel_caption,
    extract_portal_and_id,
    get_public_base_url,
    guess_title_from_url,
    normalize_listing_url,
    post_fsbo_item_to_channel,
    post_review_item_to_channel,
    verify_init_data,
)
from services.server.routes_crm import handle_crm_get, handle_crm_post
from services.server.routes_fsbo import handle_fsbo_get, handle_fsbo_post
from services.server.routes_listings import (
    handle_listings_get,
    handle_listings_patch,
    handle_listings_post,
)
from services.server.routes_valuation import handle_valuation_get

logger = logging.getLogger(__name__)


def start_ingest_server(office_app, loop: asyncio.AbstractEventLoop) -> Optional[ThreadingHTTPServer]:
    if not settings.ingest_api_key:
        logger.info("INGEST_API_KEY tanımlı değil; tarayıcı eklentisi API sunucusu başlatılmadı.")
        return None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            logger.debug("INGEST %s", format % args)

        def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Api-Key, X-Telegram-Init-Data")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorize(self, fallback_uid: int = 0) -> Optional[int]:
            """X-Telegram-Init-Data veya X-Api-Key ile doğrulanmış Telegram user_id döndürür."""
            init_data = self.headers.get("X-Telegram-Init-Data", "").strip()
            if init_data:
                for tok in (settings.office_bot_token, settings.customer_bot_token):
                    if not tok:
                        continue
                    try:
                        user_obj = verify_init_data(init_data, tok)
                        tg_uid = int(user_obj.get("id") or 0)
                        if tg_uid and (db.is_admin(tg_uid) or tg_uid in db.get_approved_agent_ids()):
                            return tg_uid
                        if tg_uid:
                            return -1
                    except Exception:
                        continue
                return None
            api_key = self.headers.get("X-Api-Key", "").strip()
            if settings.ingest_api_key and api_key == settings.ingest_api_key:
                if fallback_uid and not (db.is_admin(fallback_uid) or fallback_uid in db.get_approved_agent_ids()):
                    return -1
                return int(fallback_uid or (settings.admin_ids[0] if settings.admin_ids else 0))
            return None

        def _read_json_body(self, max_bytes: int = 1_000_000) -> Optional[Dict[str, Any]]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > max_bytes:
                    return None
                raw = self.rfile.read(length)
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return None

        def do_OPTIONS(self) -> None:
            self._send_json(200, {"ok": True})

        def do_GET(self) -> None:
            path_only = self.path.split("?")[0].rstrip("/")
            qs = parse_qs(urlparse(self.path).query)
            if (
                handle_valuation_get(self, path_only, qs)
                or handle_listings_get(self, path_only, qs)
                or handle_fsbo_get(self, path_only, qs)
                or handle_crm_get(self, path_only, qs)
            ):
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_PATCH(self) -> None:
            path_only = self.path.split("?")[0].rstrip("/")
            if handle_listings_patch(self, path_only):
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:
            path_only = self.path.split("?")[0].rstrip("/")
            if (
                handle_listings_post(self, path_only, office_app, loop)
                or handle_crm_post(self, path_only)
                or handle_fsbo_post(self, path_only, office_app, loop)
            ):
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

    server = ThreadingHTTPServer(("0.0.0.0", settings.ingest_port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="ingest-http")
    thread.start()
    logger.info("Tarayıcı eklentisi API sunucusu port %s üzerinde çalışıyor!", settings.ingest_port)
    return server


__all__ = [
    "MEDIA_DIR",
    "_extract_rooms_candidate",
    "_get_item_photo_urls",
    "_item_matches_fsbo_filters",
    "_notify_ingested",
    "build_fsbo_channel_caption",
    "build_fsbo_channel_kb",
    "build_public_media_url",
    "build_review_channel_caption",
    "db",
    "extract_portal_and_id",
    "get_public_base_url",
    "guess_title_from_url",
    "normalize_listing_url",
    "post_fsbo_item_to_channel",
    "post_review_item_to_channel",
    "start_ingest_server",
    "verify_init_data",
]
