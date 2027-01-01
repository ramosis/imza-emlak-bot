from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, parse_qsl, urlparse, urlunparse

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.constants import ParseMode

from config import BASE_DIR, DATA_DIR, MEDIA_DIR, settings
from database import db
from services.formatting import format_price
from services.fsbo_scripts import FSBO_STATUS_LABELS, fsbo_status_label
from services.hook_extractor import extract_listing_hooks
from services.market_analytics import (
    build_market_benchmarks,
    compute_market_index,
    evaluate_item_vs_market,
    extract_sqm_info,
    valuate_property,
)
from services.neighborhood_graph import default_graph
from services.poi_service import get_pois_payload
from services.normalizer import (
    clean_listing_photo_urls,
    get_fsbo_missing_bits,
    normalize_listing_type,
    normalize_neighborhood,
    normalize_property_type,
    parse_location_text,
    rooms_match,
    tr_norm,
)
from services.telegram_media import archive_and_cleanup_staged_media, normalize_image_bytes

logger = logging.getLogger(__name__)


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

    if settings.review_channel_id:
        for item in added_items:
            if not db.is_agency_item(item):
                await post_fsbo_item_to_channel(office_app.bot, item)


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
                            return -1  # authenticated Telegram user but not approved agent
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
            if path_only == "/health":
                self._send_json(200, {"ok": True, "service": "imza-ingest"})
            elif path_only == "/app":
                app_file = BASE_DIR / "webapp" / "index.html"
                if not app_file.exists():
                    self._send_json(404, {"ok": False, "error": "webapp_missing"})
                    return
                body = app_file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path_only in ("/harita", "/map"):
                map_file = BASE_DIR / "webapp" / "map.html"
                if not map_file.exists():
                    self._send_json(404, {"ok": False, "error": "map_webapp_missing"})
                    return
                body = map_file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path_only in ("/mimari", "/architecture"):
                arch_file = BASE_DIR / "webapp" / "mimari.html"
                if not arch_file.exists():
                    self._send_json(404, {"ok": False, "error": "architecture_page_missing"})
                    return
                body = arch_file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path_only == "/harita-manifest.json":
                manifest = {
                    "name": f"{settings.office_name} — Hızlı Değerleme & Harita",
                    "short_name": "İmza Harita",
                    "start_url": "/harita",
                    "display": "standalone",
                    "background_color": "#0e1116",
                    "theme_color": "#0e1116",
                }
                self._send_json(200, manifest)
            elif path_only.startswith("/media/prop/"):
                try:
                    media_id = int(path_only.split("/")[-1])
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "bad_media_id"})
                    return
                row = db.get_media_by_id(media_id)
                if not row:
                    self._send_json(404, {"ok": False, "error": "media_not_found"})
                    return
                img_bytes: Optional[bytes] = None
                fp = (row.get("file_path") or "").strip()
                if fp and Path(fp).exists():
                    try:
                        img_bytes = Path(fp).read_bytes()
                    except FileNotFoundError:
                        img_bytes = None
                        row = db.get_media_by_id(media_id) or row
                if img_bytes is None and row.get("telegram_file_id") and office_app:
                    async def _dl() -> bytes:
                        tg_file = await office_app.bot.get_file(row["telegram_file_id"])
                        return bytes(await tg_file.download_as_bytearray())
                    try:
                        img_bytes = asyncio.run_coroutine_threadsafe(_dl(), loop).result(timeout=20)
                    except Exception as exc:
                        logger.warning("Medya proxy indirilemedi (id=%s): %s", media_id, exc)
                if not img_bytes:
                    self._send_json(404, {"ok": False, "error": "media_bytes_unavailable"})
                    return
                ctype = "video/mp4" if row.get("media_type") == "video" else "image/jpeg"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(img_bytes)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(img_bytes)
            elif path_only == "/api/listings" or path_only.startswith("/api/listings/"):
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                parts = [p for p in path_only.split("/") if p]
                if len(parts) == 4 and parts[3] == "texts":
                    try:
                        prop_id = int(parts[2])
                    except ValueError:
                        self._send_json(400, {"ok": False, "error": "bad_id"})
                        return
                    prop = db.get_property(prop_id)
                    if not prop:
                        self._send_json(404, {"ok": False, "error": "not_found"})
                        return
                    from services.content_generator import generate_social_pack
                    req_lang = ((qs.get("lang") or ["tr"])[0] or "tr").strip().lower()
                    pack = generate_social_pack(prop, lang=req_lang)
                    self._send_json(200, {"ok": True, "lang": req_lang, "pack": pack})
                    return
                if len(parts) == 3:
                    try:
                        prop_id = int(parts[2])
                    except ValueError:
                        self._send_json(400, {"ok": False, "error": "bad_id"})
                        return
                    prop = db.get_property(prop_id)
                    if not prop:
                        self._send_json(404, {"ok": False, "error": "not_found"})
                        return
                    media = db.get_property_media(prop_id)
                    for m in media:
                        m["public_url"] = f"/media/prop/{int(m['id'])}"
                        m["external_url"] = build_public_media_url(m["id"])
                    pub_hist = db.list_property_publish_history(prop_id)
                    configured_platforms = {
                        "instagram": bool(settings.ig_user_id and settings.ig_access_token),
                        "facebook": bool(settings.fb_page_id and settings.fb_page_token),
                        "whatsapp": bool(settings.waha_url and settings.whatsapp_channel_id),
                        "tiktok": bool(settings.tiktok_access_token),
                    }
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "item": {
                                **prop,
                                "media": media,
                                "publish_history": pub_hist,
                                "configured_platforms": configured_platforms,
                                "is_admin": db.is_admin(auth_uid),
                            },
                        },
                    )
                    return
                lang = db.get_agent_lang(auth_uid)
                status_f = ((qs.get("status") or ["aktif"])[0] or "").strip() or None
                if status_f == "all":
                    status_f = None
                lt_f = ((qs.get("listing_type") or [""])[0] or "").strip() or None
                pt_f = ((qs.get("property_type") or [""])[0] or "").strip().lower()
                nb_f = ((qs.get("nb") or [""])[0] or "").strip().lower()
                rooms_f = ((qs.get("rooms") or [""])[0] or "").strip()
                q_f = ((qs.get("q") or [""])[0] or "").strip() or None
                try:
                    min_p = int((qs.get("min_price") or ["0"])[0] or 0)
                except ValueError:
                    min_p = 0
                try:
                    max_p = int((qs.get("max_price") or ["0"])[0] or 0)
                except ValueError:
                    max_p = 0
                try:
                    min_sqm = int((qs.get("min_sqm") or ["0"])[0] or 0)
                except ValueError:
                    min_sqm = 0
                try:
                    max_sqm = int((qs.get("max_sqm") or ["0"])[0] or 0)
                except ValueError:
                    max_sqm = 0
                sqm_mode_q = ((qs.get("sqm_mode") or ["net"])[0] or "net").strip().lower()
                if sqm_mode_q not in ("net", "gross", "auto"):
                    sqm_mode_q = "net"
                try:
                    limit_req = int((qs.get("limit") or ["25"])[0] or 25)
                except ValueError:
                    limit_req = 25
                limit_req = max(0, min(100, limit_req))
                try:
                    offset_req = max(0, int((qs.get("offset") or ["0"])[0] or 0))
                except ValueError:
                    offset_req = 0
                exclude_raw = ((qs.get("exclude_ids") or [""])[0] or "").strip()
                exclude_ids = {
                    int(tok.strip())
                    for tok in exclude_raw.split(",")
                    if tok.strip().isdigit()
                }
                client_mode = ((qs.get("client_mode") or ["0"])[0] or "0").strip() == "1"

                props = db.list_properties(
                    status=status_f,
                    listing_type=lt_f,
                    max_price=max_p or None,
                    query=q_f,
                    limit=0,
                )
                if pt_f:
                    norm_pt_f = tr_norm(normalize_property_type(pt_f))
                    props = [
                        p
                        for p in props
                        if tr_norm(normalize_property_type(str(p.get("property_type") or ""))) == norm_pt_f
                        or pt_f in tr_norm(str(p.get("property_type") or ""))
                    ]
                if min_p > 0:
                    props = [p for p in props if int(p.get("price") or 0) >= min_p]
                if nb_f:
                    props = [
                        p
                        for p in props
                        if nb_f in tr_norm(f"{p.get('neighborhood', '')} {p.get('district', '')}")
                    ]
                if rooms_f:
                    props = [p for p in props if rooms_match(str(p.get("rooms") or ""), rooms_f)]
                if min_sqm > 0 or max_sqm > 0:
                    def _prop_sqm_ok(p_row: Dict[str, Any]) -> bool:
                        eff_s, _ = extract_sqm_info(
                            p_row,
                            sqm_mode=sqm_mode_q,
                            pt=str(p_row.get("property_type") or ""),
                        )
                        if eff_s <= 0:
                            return False
                        if min_sqm > 0 and eff_s < min_sqm:
                            return False
                        if max_sqm > 0 and eff_s > max_sqm:
                            return False
                        return True
                    props = [p for p in props if _prop_sqm_ok(p)]

                total_matching = len(props)
                if exclude_ids:
                    remaining_props = [p for p in props if int(p["id"]) not in exclude_ids]
                    page_props = remaining_props[:limit_req] if limit_req > 0 else remaining_props
                    has_more = bool(limit_req > 0 and len(remaining_props) > len(page_props))
                else:
                    sliced_props = props[offset_req:] if offset_req > 0 else props
                    page_props = sliced_props[:limit_req] if limit_req > 0 else sliced_props
                    has_more = bool(limit_req > 0 and (offset_req + len(page_props)) < total_matching)

                enriched = []
                mkt_bench = {} if client_mode else build_market_benchmarks(db)
                prop_price_changes = (
                    {}
                    if client_mode
                    else db.get_price_change_map("property", [int(p["id"]) for p in page_props])
                )
                for p in page_props:
                    media = db.get_property_media(p["id"])
                    photos = [m for m in media if m.get("media_type") == "photo"]
                    videos = [m for m in media if m.get("media_type") == "video"]
                    p_copy = dict(p)
                    p_copy["price_date"] = str(p.get("price_updated_at") or p.get("created_at") or "")[:10]
                    if client_mode:
                        for secret_k in ("owner_name", "owner_phone", "owner_notes", "eids_code", "portal_url", "lat", "lng"):
                            p_copy.pop(secret_k, None)
                    else:
                        mev = evaluate_item_vs_market(p_copy, mkt_bench)
                        if mev:
                            p_copy["market_eval"] = mev
                        pc = prop_price_changes.get(int(p["id"]))
                        if pc:
                            p_copy["price_change"] = pc
                    p_copy["hooks"] = extract_listing_hooks(p_copy, include_internal=False)["hooks"][:6]
                    p_copy["media_count"] = len(media)
                    p_copy["video_count"] = len(videos)
                    p_copy["cover_url"] = f"/media/prop/{int(photos[0]['id'])}" if photos else ""
                    p_copy["photo_urls"] = [f"/media/prop/{int(m['id'])}" for m in photos[:15]]
                    p_copy["photo_labels"] = [str(m.get("room_label") or "") for m in photos[:15]]
                    enriched.append(p_copy)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "items": enriched,
                        "offset": offset_req,
                        "total": total_matching,
                        "has_more": has_more,
                        "lang": lang,
                    },
                )
            elif path_only == "/api/swipe-cards":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                uid = auth_uid
                lang = db.get_agent_lang(uid)
                nb_filter = ((qs.get("nb") or [""])[0] or "").strip()
                tab = ((qs.get("tab") or ["cards"])[0] or "cards").strip()
                focus = ((qs.get("focus") or ["all"])[0] or "all").strip()
                try:
                    limit_req = int((qs.get("limit") or ["25"])[0] or 25)
                except ValueError:
                    limit_req = 25
                limit_req = max(5, min(100, limit_req))
                try:
                    offset_req = max(0, int((qs.get("offset") or ["0"])[0] or 0))
                except ValueError:
                    offset_req = 0
                exclude_raw = ((qs.get("exclude_ids") or [""])[0] or "").strip()
                exclude_ids = {
                    int(tok.strip())
                    for tok in exclude_raw.split(",")
                    if tok.strip().isdigit()
                }

                need_all_hooks = focus in ("takas", "acil")

                def _to_fsbo_card(x: Dict[str, Any], src_name: str) -> Dict[str, Any]:
                    photos = _get_item_photo_urls(x)
                    st = x.get("status") or "yeni"
                    fallback_title = "FSBO-Inserat" if lang == "de" else "FSBO İlanı"
                    is_ro = bool(x.get("read_only"))
                    t_reason = str(x.get("territory_reason") or "")
                    t_owner_id = int(x.get("territory_owner_id") or 0)
                    t_owner_name = str(x.get("territory_owner_name") or "")
                    adv_name = x.get("advertiser_name") or x.get("owner_name") or ""
                    adv_phone = x.get("phone") or ""
                    card_url = x.get("listing_url") or ""
                    if is_ro:
                        adv_phone = ""
                        card_url = ""
                        if t_reason in ("other_agent", "assigned_other"):
                            adv_name = (
                                "🔒 Geschützt (Gebietsschutz)"
                                if lang == "de"
                                else "🔒 Gizli (Bölge Korumalı)"
                            )
                        else:
                            adv_name = (
                                "🔒 Nur Ansicht"
                                if lang == "de"
                                else "🔒 Salt-Okunur (Bilgi Modu)"
                            )
                    card_d = {
                        "id": x["id"],
                        "source": src_name,
                        "status": st,
                        "status_label": fsbo_status_label(st, lang),
                        "title": x.get("title") or x.get("owner_name") or fallback_title,
                        "price": x.get("price") or 0,
                        "gross_sqm": x.get("gross_sqm") or 0,
                        "net_sqm": x.get("net_sqm") or 0,
                        "location_text": x.get("district") or "",
                        "neighborhood_std": x.get("neighborhood_std") or "",
                        "property_type": x.get("property_type") or "Daire",
                        "listing_type": x.get("listing_type") or "",
                        "building_age": x.get("building_age") or "",
                        "in_site": int(x.get("in_site") or 0),
                        "builder_name": x.get("builder_name") or "",
                        "description": x.get("description") or "",
                        "specs_text": x.get("specs_text") or "",
                        "advertiser_name": adv_name,
                        "advertiser_phone": adv_phone,
                        "listing_date": x.get("listing_date") or (x.get("next_call_at") or "")[:10],
                        "price_date": str(x.get("price_updated_at") or x.get("created_at") or "")[:10],
                        "next_call_at": (x.get("next_call_at") or "")[:10],
                        "url": card_url,
                        "lat": float(x.get("lat") or 0),
                        "lng": float(x.get("lng") or 0),
                        "photo_url": photos[0] if photos else "",
                        "photo_urls": photos,
                        "seller_type": x.get("seller_type") or "",
                        "read_only": is_ro,
                        "territory_owner_id": t_owner_id,
                        "territory_owner_name": t_owner_name,
                        "territory_reason": t_reason,
                        "est_value_low": int(x.get("est_value_low") or 0),
                        "est_value_mid": int(x.get("est_value_mid") or 0),
                        "est_value_high": int(x.get("est_value_high") or 0),
                        "est_delta_pct": int(x.get("est_delta_pct") or 0),
                        "est_bench_label": str(x.get("est_bench_label") or ""),
                        "est_updated_at": str(x.get("est_updated_at") or "")[:10],
                    }
                    if need_all_hooks:
                        h_info = extract_listing_hooks(card_d, include_internal=False)
                        card_d["hooks"] = h_info["hooks"][:6]
                        card_d["_hook_keys"] = sorted(h_info["keys"])
                        if h_info["builder_name"] and not card_d["builder_name"]:
                            card_d["builder_name"] = h_info["builder_name"]
                    return card_d

                if tab == "recall":
                    raw_leads = db.list_fsbo_leads_by_statuses(
                        ["ulasilamadi", "tekrar_ara", "gorusuldu", "randevu"],
                        limit=0,
                        order_by_call=True,
                    )
                    allowed, meta = db.filter_items_for_agent(
                        uid, raw_leads, "district", {"yeni", "ulasilamadi", "tekrar_ara", "randevu"}
                    )
                    items_out = [_to_fsbo_card(x, "recall") for x in allowed]
                elif tab == "agency":
                    raw_agency = db.list_fsbo_leads(status="emlak_ofisi", exclude_agency=False, limit=0)
                    items_out = [_to_fsbo_card(x, "agency") for x in raw_agency]
                    meta = {"restricted_to_own": False}
                elif tab == "explore":
                    raw_all = db.list_fsbo_leads_by_statuses(
                        ["yeni", "ulasilamadi", "tekrar_ara", "gorusuldu", "randevu"],
                        limit=0,
                        order_by_call=False,
                    )
                    non_agency = [x for x in raw_all if not db.is_agency_item(x)]
                    allowed, meta = db.annotate_explore_items_for_agent(uid, non_agency, "district", {"yeni"})
                    items_out = [_to_fsbo_card(x, "explore") for x in allowed]
                else:
                    # İncelenmemiş FSBO kartı = yeni kart (yeni statusündeki açık kayıtlar)
                    raw_new = db.list_fsbo_leads(status="yeni", exclude_agency=True, limit=0)
                    non_agency = [x for x in raw_new if not db.is_agency_item(x)]
                    allowed, meta = db.filter_items_for_agent(uid, non_agency, "district", {"yeni"})
                    items_out = [_to_fsbo_card(x, "fsbo") for x in allowed]

                own_regs = db.get_agent_regions(uid)
                claimed_regs = db.get_other_agents_regions(uid) if not db.is_admin(uid) else []
                rec_targets = default_graph.recommend_fsbo_targets(own_regs, claimed_regs) if own_regs else []
                opp_map = {r["target"]: r for r in rec_targets}
                if opp_map:
                    for it in items_out:
                        parsed_loc = parse_location_text(str(it.get("location_text") or ""))
                        nb_std = normalize_neighborhood(it.get("neighborhood_std") or parsed_loc.get("neighborhood") or "")
                        opp = opp_map.get(nb_std)
                        if opp:
                            it["opportunity_score"] = opp["score"]
                            it["opportunity_reasons"] = opp.get("reasons") or []

                def _matches_focus(it: Dict[str, Any]) -> bool:
                    if focus == "all":
                        return True
                    hkeys = set(it.get("_hook_keys") or [])
                    lt_eff = normalize_listing_type(
                        f"{it.get('listing_type', '')} {it.get('url', '')} {it.get('title', '')}",
                        int(it.get("price") or 0),
                    )
                    if focus == "takas":
                        return "swap" in hkeys
                    if focus == "acil":
                        return "urgent" in hkeys
                    if focus == "satilik":
                        return lt_eff in ("satilik", "devren_satilik", "kat_karsiligi")
                    if focus == "kiralik":
                        return lt_eff in ("kiralik", "devren_kiralik", "gunluk_kiralik")
                    if focus == "talep_eslesen":
                        return bool(it.get("matched_requests"))
                    if focus == "fiyat_dusen":
                        pc = it.get("price_change")
                        return bool(pc and int(pc.get("delta_pct") or 0) < 0)
                    return True

                nbs = sorted(
                    {
                        normalize_neighborhood(
                            str(x.get("neighborhood_std") or "")
                            or parse_location_text(str(x.get("location_text") or "")).get("neighborhood")
                            or ""
                        )
                        for x in items_out
                    }
                )
                nbs = [n for n in nbs if n]

                requests_pool: Optional[List[Dict[str, Any]]] = None
                if focus == "talep_eslesen":
                    requests_pool = db.list_client_requests(limit=500)
                    for it in items_out:
                        it["matched_requests"] = db.match_fsbo_with_requests(
                            it, flex_ratio=0.15, requests_pool=requests_pool
                        )

                if focus == "fiyat_dusen":
                    all_pc_map = db.get_price_change_map("fsbo", [int(it["id"]) for it in items_out])
                    for it in items_out:
                        pc = all_pc_map.get(int(it["id"]))
                        if pc:
                            it["price_change"] = pc

                items_out = [x for x in items_out if _matches_focus(x)]
                if nb_filter:
                    nb_f_norm = tr_norm(normalize_neighborhood(nb_filter))
                    items_out = [
                        x
                        for x in items_out
                        if tr_norm(normalize_neighborhood(str(x.get("neighborhood_std") or ""))) == nb_f_norm
                        or nb_f_norm in tr_norm(str(x.get("location_text") or ""))
                    ]
                pt_filter = ((qs.get("property_type") or [""])[0] or "").strip()
                if pt_filter and tr_norm(pt_filter) != "tumu":
                    pt_f_norm = tr_norm(normalize_property_type(pt_filter))
                    items_out = [
                        x
                        for x in items_out
                        if tr_norm(normalize_property_type(str(x.get("property_type") or "Daire"))) == pt_f_norm
                    ]
                q_fsbo = ((qs.get("q") or [""])[0] or "").strip()
                if q_fsbo:
                    qn = tr_norm(q_fsbo)
                    items_out = [
                        x
                        for x in items_out
                        if qn in tr_norm(
                            f"{x.get('title', '')} {x.get('location_text', '')} {x.get('neighborhood_std', '')} {x.get('specs_text', '')} {x.get('advertiser_name', '')} {x.get('builder_name', '')}"
                        )
                    ]
                rooms_filter = ((qs.get("rooms") or [""])[0] or "").strip()
                try:
                    min_price = int((qs.get("min_price") or ["0"])[0] or 0)
                except ValueError:
                    min_price = 0
                try:
                    max_price = int((qs.get("max_price") or ["0"])[0] or 0)
                except ValueError:
                    max_price = 0
                try:
                    min_sqm_f = int((qs.get("min_sqm") or ["0"])[0] or 0)
                except ValueError:
                    min_sqm_f = 0
                try:
                    max_sqm_f = int((qs.get("max_sqm") or ["0"])[0] or 0)
                except ValueError:
                    max_sqm_f = 0
                sqm_mode_f = ((qs.get("sqm_mode") or ["net"])[0] or "net").strip().lower()
                if sqm_mode_f not in ("net", "gross", "auto"):
                    sqm_mode_f = "net"
                if rooms_filter or min_price > 0 or max_price > 0 or min_sqm_f > 0 or max_sqm_f > 0:
                    items_out = [
                        x
                        for x in items_out
                        if _item_matches_fsbo_filters(
                            x,
                            rooms_filter,
                            min_price,
                            max_price,
                            min_sqm=min_sqm_f,
                            max_sqm=max_sqm_f,
                            sqm_mode=sqm_mode_f,
                        )
                    ]
                if rec_targets and not nb_filter:
                    items_out.sort(key=lambda x: float(x.get("opportunity_score") or 0.0), reverse=True)

                total_matching = len(items_out)
                if exclude_ids:
                    remaining_items = [x for x in items_out if int(x["id"]) not in exclude_ids]
                    page_items = remaining_items[:limit_req]
                    has_more = len(remaining_items) > len(page_items)
                else:
                    page_items = items_out[offset_req : offset_req + limit_req]
                    has_more = (offset_req + len(page_items)) < total_matching

                if focus != "talep_eslesen" and page_items:
                    if requests_pool is None:
                        requests_pool = db.list_client_requests(limit=500)
                    for it in page_items:
                        it["matched_requests"] = db.match_fsbo_with_requests(
                            it, flex_ratio=0.15, requests_pool=requests_pool
                        )

                if page_items:
                    from db_parts.contacts import normalize_phone_key

                    fsbo_price_changes = db.get_price_change_map(
                        "fsbo", [int(it["id"]) for it in page_items]
                    )
                    phone_stats = db.get_phone_listing_counts(
                        [str(it.get("advertiser_phone") or "") for it in page_items if not it.get("read_only")]
                    )
                    for it in page_items:
                        est_mid = int(it.get("est_value_mid") or 0)
                        if est_mid > 0:
                            d_pct = int(it.get("est_delta_pct") or 0)
                            sqm_eff, sqm_kind_eff = extract_sqm_info(
                                it, sqm_mode="net", pt=str(it.get("property_type") or "")
                            )
                            pps_eff = int(round(int(it.get("price") or 0) / sqm_eff)) if sqm_eff >= 15 else 0
                            it["market_eval"] = {
                                "price_per_sqm": pps_eff,
                                "bench_median_m2": int(round(est_mid / sqm_eff)) if sqm_eff >= 15 else 0,
                                "sqm_kind": sqm_kind_eff,
                                "delta_pct": d_pct,
                                "band": "deal" if d_pct <= -12 else ("high" if d_pct >= 15 else "fair"),
                                "bench_label": str(it.get("est_bench_label") or ""),
                                "est_value_low": int(it.get("est_value_low") or 0),
                                "est_value_mid": est_mid,
                                "est_value_high": int(it.get("est_value_high") or 0),
                                "est_updated_at": str(it.get("est_updated_at") or ""),
                            }
                        if "hooks" not in it:
                            h_info = extract_listing_hooks(it, include_internal=False)
                            it["hooks"] = h_info["hooks"][:6]
                            if h_info["builder_name"] and not it["builder_name"]:
                                it["builder_name"] = h_info["builder_name"]
                        pc = fsbo_price_changes.get(int(it["id"]))
                        if pc:
                            it["price_change"] = pc
                        if not it.get("read_only"):
                            pk = normalize_phone_key(str(it.get("advertiser_phone") or ""))
                            ps = phone_stats.get(pk) if pk else None
                            if ps:
                                it["phone_listing_count"] = int(ps.get("count") or 0)
                                it["phone_prev_olumsuz"] = int(ps.get("prev_olumsuz") or 0)
                                it["phone_norm"] = pk
                for it in page_items:
                    it.pop("_hook_keys", None)

                self._send_json(200, {
                    "ok": True,
                    "items": page_items,
                    "offset": offset_req,
                    "total": total_matching,
                    "has_more": has_more,
                    "lang": lang,
                    "neighborhoods": nbs,
                    "restricted_to_own": bool(meta.get("restricted_to_own")),
                    "recommended_targets": rec_targets[:5],
                })
            elif path_only == "/api/fsbo-recommendations":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                src = ((qs.get("source") or [""])[0] or "").strip()
                srcs = [src] if src else db.get_agent_regions(auth_uid)
                if not srcs:
                    srcs = ["Zafertepe"]
                claimed = db.get_other_agents_regions(auth_uid) if not db.is_admin(auth_uid) else []
                recs = default_graph.recommend_fsbo_targets(srcs, claimed)
                spill = default_graph.demand_spillover(srcs[0], threshold=0.65)
                self._send_json(200, {"ok": True, "sources": srcs, "recommendations": recs, "spillover": spill})
            elif path_only == "/api/missing-detail-links":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                mode = ((qs.get("mode") or ["fsbo"])[0] or "fsbo").strip().lower()
                pool: List[Dict[str, Any]] = []
                seen_urls: set[str] = set()
                with db.connect() as conn:
                    if mode == "agency":
                        fs_rows = conn.execute(
                            """
                            SELECT * FROM fsbo_leads
                            WHERE COALESCE(listing_url, '') != ''
                              AND status = 'emlak_ofisi'
                            ORDER BY id DESC LIMIT 220
                            """
                        ).fetchall()
                    else:
                        fs_rows = conn.execute(
                            """
                            SELECT * FROM fsbo_leads
                            WHERE COALESCE(listing_url, '') != ''
                              AND status NOT IN ('emlak_ofisi', 'olumsuz', 'portfoye_donustu', 'yayinda_degil')
                            ORDER BY id DESC LIMIT 220
                            """
                        ).fetchall()
                    for r in fs_rows:
                        d = dict(r)
                        if "yayinda degil" in tr_norm(d.get("seller_type") or ""):
                            continue
                        if mode != "agency" and db.is_agency_item(d):
                            continue
                        u = str(d.get("listing_url") or "").strip().split("?")[0].rstrip("/")
                        if not u or u in seen_urls:
                            continue
                        missing_bits = (
                            db.get_agency_missing_bits(d)
                            if mode == "agency"
                            else get_fsbo_missing_bits(d)
                        )
                        if not missing_bits:
                            continue
                        seen_urls.add(u)
                        pool.append(
                            {
                                "id": d["id"],
                                "source": "agency" if mode == "agency" else "fsbo",
                                "url": u,
                                "external_id": d.get("external_id") or "",
                                "title": d.get("title") or f"{d.get('property_type') or 'İlan'} • {d.get('district') or ('İlan #' + str(d['id']))}",
                                "price": int(d.get("price") or 0),
                                "gross_sqm": int(d.get("gross_sqm") or 0),
                                "net_sqm": int(d.get("net_sqm") or 0),
                                "location_text": d.get("district") or d.get("neighborhood") or "",
                                "status": d.get("status") or ("emlak_ofisi" if mode == "agency" else "yeni"),
                                "seller_type": d.get("seller_type") or ("Emlak Ofisi / Firma" if mode == "agency" else ""),
                                "assigned_to": int(d.get("assigned_to") or 0),
                                "missing_hint": ", ".join(missing_bits),
                            }
                        )
                if mode == "agency":
                    filtered = pool
                else:
                    filtered, _ = db.filter_items_for_agent(
                        auth_uid, pool, "location_text", {"yeni", "ulasilamadi", "tekrar_ara", "randevu"}
                    )
                self._send_json(200, {"ok": True, "mode": mode, "items": filtered[:60], "count": len(filtered)})
            elif path_only == "/api/requests" or path_only.startswith("/api/requests/"):
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                parts = [p for p in path_only.split("/") if p]
                if len(parts) == 4 and parts[3] == "matches":
                    try:
                        req_id = int(parts[2])
                    except ValueError:
                        self._send_json(400, {"ok": False, "error": "bad_id"})
                        return
                    req_obj = db.get_client_request(req_id)
                    if not req_obj:
                        self._send_json(404, {"ok": False, "error": "not_found"})
                        return
                    matched_props = db.find_matching_properties(req_obj)
                    fsbo_pool = db.list_fsbo_leads_by_statuses(
                        ["yeni", "tekrar_ara", "ulasilamadi", "gorusuldu", "randevu"],
                        limit=150,
                    )
                    matched_fsbo = []
                    for f in fsbo_pool:
                        if db.is_agency_item(f):
                            continue
                        hits = db.match_fsbo_with_requests(f, flex_ratio=0.15)
                        if any(h["id"] == req_id for h in hits):
                            matched_fsbo.append(
                                {
                                    "id": f["id"],
                                    "title": f.get("title") or f.get("owner_name") or "FSBO İlanı",
                                    "price": f.get("price") or 0,
                                    "advertiser_phone": f.get("phone") or "",
                                    "location_text": f.get("district") or "",
                                    "url": f.get("listing_url") or "",
                                }
                            )
                    self._send_json(200, {"ok": True, "request": req_obj, "properties": matched_props[:25], "fsbo": matched_fsbo[:25]})
                    return
                reqs = db.list_client_requests(limit=60)
                for r in reqs:
                    r["matched_count"] = len(db.find_matching_properties(r))
                self._send_json(200, {"ok": True, "items": reqs})
            elif path_only == "/api/seller-leads":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                leads = db.list_seller_leads(only_open=True, limit=60)
                self._send_json(200, {"ok": True, "items": leads})
            elif path_only == "/api/office-overview":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                stats = db.get_stats()
                pub = db.get_publish_stats()
                tasks = db.list_photo_tasks(auth_uid)
                weekly = db.get_weekly_performance(days=7)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "office_name": settings.office_name,
                        "stats": stats,
                        "publish": pub,
                        "photo_tasks": tasks[:20],
                        "weekly_report": weekly,
                        "is_admin": db.is_admin(auth_uid),
                        "my_regions": db.get_agent_regions(auth_uid),
                        "lang": db.get_agent_lang(auth_uid),
                    },
                )
            elif path_only == "/api/market-index":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                lt_q = ((qs.get("listing_type") or ["satilik"])[0] or "satilik").strip()
                pt_q = ((qs.get("property_type") or ["Daire"])[0] or "Daire").strip()
                age_q = ((qs.get("age_bucket") or [""])[0] or "").strip()
                site_q = ((qs.get("in_site") or [""])[0] or "").strip()
                rooms_q = ((qs.get("rooms") or [""])[0] or "").strip()
                sqm_q = ((qs.get("sqm_mode") or ["net"])[0] or "net").strip().lower()
                if sqm_q not in ("net", "gross", "auto"):
                    sqm_q = "net"
                src_q = ((qs.get("source") or ["all"])[0] or "all").strip()
                try:
                    days_q = int((qs.get("days") or ["90"])[0] or 90)
                except ValueError:
                    days_q = 90
                res = compute_market_index(
                    db,
                    listing_type=lt_q,
                    property_type=pt_q,
                    age_bucket=age_q,
                    in_site=site_q,
                    rooms=rooms_q,
                    sqm_mode=sqm_q,
                    days=max(0, days_q),
                    source_filter=src_q,
                )
                self._send_json(200, {"ok": True, "lang": db.get_agent_lang(auth_uid), **res})
            elif path_only == "/api/valuate":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                def _pf(name: str, default: float = 0.0) -> float:
                    try:
                        return float((qs.get(name) or [str(default)])[0] or default)
                    except ValueError:
                        return default
                def _pi(name: str, default: int = 0) -> int:
                    try:
                        return int((qs.get(name) or [str(default)])[0] or default)
                    except ValueError:
                        return default
                res = valuate_property(
                    db,
                    lat=_pf("lat", 0.0),
                    lng=_pf("lng", 0.0),
                    radius_m=_pi("radius_m", 500),
                    neighborhood=((qs.get("neighborhood") or [""])[0] or "").strip(),
                    listing_type=((qs.get("listing_type") or ["satilik"])[0] or "satilik").strip(),
                    property_category=((qs.get("property_category") or [""])[0] or "").strip(),
                    property_type=((qs.get("property_type") or ["Daire"])[0] or "Daire").strip(),
                    area_band=((qs.get("area_band") or [""])[0] or "").strip(),
                    land_zoning=((qs.get("land_zoning") or [""])[0] or "").strip(),
                    land_deed=((qs.get("land_deed") or [""])[0] or "").strip(),
                    sqm=_pi("sqm", 100),
                    rooms=((qs.get("rooms") or [""])[0] or "").strip(),
                    age_bucket=((qs.get("age_bucket") or [""])[0] or "").strip(),
                    in_site=((qs.get("in_site") or [""])[0] or "").strip(),
                    days=max(0, _pi("days", 90)),
                    source_filter=((qs.get("source") or ["all"])[0] or "all").strip(),
                    sqm_mode=((qs.get("sqm_mode") or ["net"])[0] or "net").strip().lower(),
                    strict_radius=((qs.get("strict_radius") or ["0"])[0] or "0").strip() == "1",
                    distance_mode=((qs.get("distance_mode") or ["straight"])[0] or "straight").strip(),
                    inflation_monthly_pct=_pf("inflation_monthly_pct", 0.0),
                    inflation_mode=((qs.get("inflation_mode") or ["fixed"])[0] or "fixed").strip(),
                )
                self._send_json(200, res)
            elif path_only == "/api/pois":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                cats_raw = ((qs.get("cats") or [""])[0] or "").strip()
                cats = [c for c in cats_raw.split(",") if c.strip()] if cats_raw else None
                self._send_json(200, get_pois_payload(cats=cats))
            elif path_only == "/api/contacts":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                q_str = ((qs.get("q") or [""])[0] or "").strip()
                filt = ((qs.get("filter") or ["all"])[0] or "all").strip().lower()
                only_bl = filt == "blacklist"
                only_multi = filt == "multi"
                role_f = "" if filt in ("all", "blacklist", "multi") else filt
                res = db.list_contacts(
                    q=q_str,
                    role_filter=role_f,
                    only_blacklisted=only_bl,
                    only_multi=only_multi,
                    user_id=auth_uid,
                    limit=80,
                )
                self._send_json(200, res)
            elif path_only == "/api/contacts/detail":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                phone_q = ((qs.get("phone") or [""])[0] or "").strip()
                res = db.get_contact_detail_by_phone(phone_q, user_id=auth_uid)
                self._send_json(200 if res.get("ok") else 400, res)
            elif path_only == "/api/publish-stats":
                qs = parse_qs(urlparse(self.path).query)
                uid_q = int((qs.get("uid") or ["0"])[0] or 0)
                auth_uid = self._authorize(uid_q)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                self._send_json(200, {"ok": True, **db.get_publish_stats()})
            else:
                self._send_json(404, {"ok": False, "error": "not_found"})

        def do_PATCH(self) -> None:
            path_only = self.path.split("?")[0].rstrip("/")
            parts = [p for p in path_only.split("/") if p]
            if len(parts) != 3 or parts[0] != "api" or parts[1] != "listings":
                self._send_json(404, {"ok": False, "error": "not_found"})
                return
            try:
                prop_id = int(parts[2])
            except ValueError:
                self._send_json(400, {"ok": False, "error": "bad_id"})
                return
            data = self._read_json_body()
            if data is None:
                self._send_json(400, {"ok": False, "error": "invalid_json"})
                return
            auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
            if auth_uid is None:
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            if auth_uid < 0:
                self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                return
            prop = db.get_property(prop_id)
            if not prop:
                self._send_json(404, {"ok": False, "error": "not_found"})
                return
            allowed_patch = {}
            for k in (
                "title",
                "price",
                "status",
                "description",
                "features",
                "rooms",
                "area_sqm",
                "gross_sqm",
                "net_sqm",
                "floor",
                "dues",
                "building_age",
                "heating",
                "ada_no",
                "parsel_no",
                "zoning_status",
                "builder_name",
                "owner_name",
                "owner_phone",
                "owner_notes",
                "neighborhood",
                "district",
                "eids_code",
                "portal_url",
                "listing_type",
                "property_type",
            ):
                if k in data and data[k] is not None:
                    allowed_patch[k] = data[k]
            if ("gross_sqm" in allowed_patch or "net_sqm" in allowed_patch) and "area_sqm" not in allowed_patch:
                allowed_patch["area_sqm"] = int(allowed_patch.get("net_sqm") or prop.get("net_sqm") or allowed_patch.get("gross_sqm") or prop.get("gross_sqm") or prop.get("area_sqm") or 0)
            if not allowed_patch:
                self._send_json(400, {"ok": False, "error": "no_fields"})
                return
            updated = db.update_property_fields(prop_id, allowed_patch)
            self._send_json(200, {"ok": True, "item": updated})

        def do_POST(self) -> None:
            path_only = self.path.split("?")[0].rstrip("/")
            if path_only == "/api/listings":
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid_json"})
                    return
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                if not str(data.get("title") or "").strip():
                    self._send_json(400, {"ok": False, "error": "title_required"})
                    return
                prop = db.add_property(
                    {
                        "listing_type": data.get("listing_type") or "satilik",
                        "property_type": data.get("property_type") or "Daire",
                        "city": data.get("city") or settings.office_city,
                        "district": data.get("district") or "Merkez",
                        "neighborhood": data.get("neighborhood") or "",
                        "title": str(data["title"]).strip()[:140],
                        "rooms": str(data.get("rooms") or ""),
                        "area_sqm": int(data.get("area_sqm") or data.get("net_sqm") or data.get("gross_sqm") or 0),
                        "gross_sqm": int(data.get("gross_sqm") or 0),
                        "net_sqm": int(data.get("net_sqm") or 0),
                        "floor": str(data.get("floor") or ""),
                        "dues": int(data.get("dues") or 0),
                        "building_age": str(data.get("building_age") or ""),
                        "heating": str(data.get("heating") or ""),
                        "ada_no": str(data.get("ada_no") or ""),
                        "parsel_no": str(data.get("parsel_no") or ""),
                        "zoning_status": str(data.get("zoning_status") or ""),
                        "builder_name": str(data.get("builder_name") or ""),
                        "price": int(data.get("price") or 0),
                        "features": str(data.get("features") or ""),
                        "description": str(data.get("description") or ""),
                        "owner_name": str(data.get("owner_name") or ""),
                        "owner_phone": str(data.get("owner_phone") or ""),
                        "owner_notes": str(data.get("owner_notes") or ""),
                        "eids_code": str(data.get("eids_code") or ""),
                        "created_by": auth_uid,
                    }
                )
                if prop.get("status", "aktif") not in ("pasif", "satildi"):
                    db.ensure_photo_task(prop["id"], prop["code"], prop["title"], auth_uid)
                self._send_json(200, {"ok": True, "item": prop})
                return

            if path_only.startswith("/api/listings/") and path_only.endswith("/delete") and len([p for p in path_only.split("/") if p]) == 4:
                parts = [p for p in path_only.split("/") if p]
                try:
                    prop_id = int(parts[2])
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "bad_id"})
                    return
                data = self._read_json_body(max_bytes=50_000) or {}
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                prop = db.get_property(prop_id)
                if not prop:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                if db.is_admin(auth_uid):
                    import shutil as _shutil
                    deleted = db.delete_property(prop_id)
                    if deleted:
                        pdir = MEDIA_DIR / deleted["code"]
                        if pdir.exists():
                            _shutil.rmtree(pdir, ignore_errors=True)
                    self._send_json(200, {"ok": True, "mode": "deleted"})
                else:
                    reason = str(data.get("reason") or "Mini App silme talebi")[:160]
                    req_row = db.add_delete_request(prop_id, prop["code"], prop["title"], auth_uid, reason)
                    self._send_json(200, {"ok": True, "mode": "requested", "request_id": req_row["id"]})
                return

            if path_only.startswith("/api/listings/") and path_only.endswith("/publish"):
                parts = [p for p in path_only.split("/") if p]
                try:
                    prop_id = int(parts[2])
                except (ValueError, IndexError):
                    self._send_json(400, {"ok": False, "error": "bad_id"})
                    return
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid_json"})
                    return
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                prop = db.get_property(prop_id)
                if not prop:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                platforms = data.get("platforms") or ["instagram", "facebook", "whatsapp"]
                queued = db.enqueue_publish(prop_id, [str(p) for p in platforms])
                self._send_json(200, {"ok": True, "queued": queued})
                return

            if path_only.startswith("/api/listings/") and path_only.endswith("/photos"):
                parts = [p for p in path_only.split("/") if p]
                if len(parts) != 4:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                try:
                    prop_id = int(parts[2])
                except (ValueError, IndexError):
                    self._send_json(400, {"ok": False, "error": "bad_id"})
                    return
                data = self._read_json_body(max_bytes=12_000_000)
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid_json"})
                    return
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                prop = db.get_property(prop_id)
                if not prop:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                b64 = str(data.get("data_base64") or "").split(",")[-1].strip()
                if not b64:
                    self._send_json(400, {"ok": False, "error": "missing_image"})
                    return
                try:
                    raw_bytes = base64.b64decode(b64)
                except Exception:
                    self._send_json(400, {"ok": False, "error": "bad_base64"})
                    return
                try:
                    img_bytes = normalize_image_bytes(raw_bytes)
                except ValueError:
                    self._send_json(400, {"ok": False, "error": "invalid_image"})
                    return
                prop_dir = MEDIA_DIR / prop["code"]
                prop_dir.mkdir(parents=True, exist_ok=True)
                fname = f"mini_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}.jpg"
                fpath = prop_dir / fname
                fpath.write_bytes(img_bytes)
                existing_photos = [
                    m for m in db.get_property_media(prop_id) if m.get("media_type") == "photo"
                ]
                room_label = str(data.get("room_label") or "")[:30]
                is_cover_flag = 1 if (bool(data.get("is_cover")) or len(existing_photos) == 0) else 0
                mid = db.add_media(
                    prop_id,
                    "photo",
                    file_path=str(fpath),
                    telegram_file_id="",
                    room_label=room_label,
                    is_cover=is_cover_flag,
                )
                if office_app:
                    asyncio.run_coroutine_threadsafe(
                        archive_and_cleanup_staged_media(
                            office_app.bot,
                            db,
                            prop,
                            mid,
                            "photo",
                            file_path_str=str(fpath),
                            telegram_file_id="",
                            room_label=room_label,
                        ),
                        loop,
                    )
                self._send_json(200, {"ok": True, "media_id": mid, "public_url": build_public_media_url(mid)})
                return

            if path_only.startswith("/api/listings/") and "/photos/" in path_only:
                parts = [p for p in path_only.split("/") if p]
                if len(parts) == 6 and parts[0] == "api" and parts[1] == "listings" and parts[3] == "photos" and parts[5] in ("cover", "delete"):
                    try:
                        prop_id = int(parts[2])
                        media_id = int(parts[4])
                    except ValueError:
                        self._send_json(400, {"ok": False, "error": "bad_id"})
                        return
                    data = self._read_json_body(max_bytes=50_000) or {}
                    auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                    if auth_uid is None:
                        self._send_json(401, {"ok": False, "error": "unauthorized"})
                        return
                    if auth_uid < 0:
                        self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                        return
                    prop = db.get_property(prop_id)
                    item = db.get_media_item(media_id)
                    if not prop or not item or int(item["property_id"]) != prop_id:
                        self._send_json(404, {"ok": False, "error": "not_found"})
                        return
                    if parts[5] == "cover":
                        db.set_cover_media(prop_id, media_id)
                        self._send_json(200, {"ok": True})
                        return
                    fp = (item.get("file_path") or "").strip()
                    if fp:
                        try:
                            Path(fp).unlink(missing_ok=True)
                        except OSError:
                            pass
                    db.delete_media(media_id)
                    rem_photos = [m for m in db.get_property_media(prop_id) if m.get("media_type") == "photo"]
                    if rem_photos and not any(m.get("is_cover") for m in rem_photos):
                        db.set_cover_media(prop_id, int(rem_photos[0]["id"]))
                    elif not rem_photos and prop.get("status", "aktif") not in ("pasif", "satildi"):
                        db.ensure_photo_task(
                            prop_id,
                            prop["code"],
                            prop["title"],
                            int(prop.get("created_by") or auth_uid),
                        )
                    self._send_json(200, {"ok": True})
                    return

            if path_only == "/api/swipe-action":
                data = self._read_json_body(max_bytes=50_000)
                if data is None:
                    self._send_json(400, {"ok": False, "error": "bad_request"})
                    return
                try:
                    rev_id = int(data["id"])
                    action = data["action"]
                    source = (data.get("source") or "review").strip()
                    days_param = int(data.get("days") or 0)
                    note_param = (data.get("note") or "").strip()
                    req_uid = int(data.get("telegram_user_id") or 0)
                except Exception:
                    self._send_json(400, {"ok": False, "error": "bad_request"})
                    return
                auth_uid = self._authorize(req_uid)
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                uid = auth_uid
                lead = db.get_fsbo_lead(rev_id)
                if not lead:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                access = db.check_fsbo_territory_access(uid, lead, "district", has_unfinished_own=False)
                if access.get("read_only"):
                    self._send_json(
                        403,
                        {
                            "ok": False,
                            "error": "territory_protected",
                            "owner_name": access.get("territory_owner_name") or "",
                        },
                    )
                    return
                from services.fsbo_scripts import reminder_iso_from_days

                if action == "restore_fsbo":
                    db.upsert_fsbo_ingest({**lead, "url": lead.get("listing_url") or "", "seller_type": "Sahibinden"})
                    db.update_fsbo_lead_action(rev_id, "yeni", "", note_param, assigned_to=uid)
                elif action == "agency":
                    db.upsert_fsbo_ingest({**lead, "url": lead.get("listing_url") or "", "seller_type": "Emlak Ofisi / Firma"})
                    db.update_fsbo_lead_action(rev_id, "emlak_ofisi", "", note_param, assigned_to=uid)
                elif action == "blacklist":
                    db.update_fsbo_lead_action(
                        rev_id,
                        "olumsuz",
                        "",
                        f"🚫 Kara Liste{(': ' + note_param) if note_param else ''}",
                        assigned_to=uid,
                    )
                    lead_phone = str(lead.get("phone") or "").strip()
                    if lead_phone:
                        db.set_contact_blacklist(
                            lead_phone,
                            blacklisted=True,
                            reason=note_param,
                            user_id=uid,
                            full_name=str(lead.get("advertiser_name") or lead.get("owner_name") or ""),
                        )
                elif action in ("skip", "reject", "olumsuz"):
                    db.update_fsbo_lead_action(rev_id, "olumsuz", "", note_param, assigned_to=uid)
                else:
                    if action == "contacted":
                        fsbo_status, days = "gorusuldu", days_param or 15
                    elif action == "unreachable":
                        fsbo_status, days = "ulasilamadi", days_param or 1
                    elif action in ("recall", "recall_3d", "recall_7d", "recall_expire"):
                        fsbo_status = "tekrar_ara"
                        days = days_param or (3 if action == "recall_3d" else 7 if action == "recall_7d" else 25 if action == "recall_expire" else 1)
                    else:
                        fsbo_status, days = "yeni", days_param or 15
                    db.update_fsbo_lead_action(
                        rev_id, fsbo_status, reminder_iso_from_days(days), note_param, assigned_to=uid
                    )
                self._send_json(200, {"ok": True})
                return

            if path_only == "/api/contacts":
                data = self._read_json_body(max_bytes=20_000)
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid_json"})
                    return
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                c = db.upsert_contact(
                    phone=str(data.get("phone") or "").strip(),
                    full_name=str(data.get("full_name") or "").strip(),
                    role_tag=str(data.get("role_tag") or "other").strip(),
                    notes=str(data.get("notes") or "").strip(),
                    created_by=auth_uid,
                )
                if not c:
                    self._send_json(400, {"ok": False, "error": "invalid_phone"})
                    return
                self._send_json(200, {"ok": True, "contact": c})
                return

            if path_only == "/api/contacts/blacklist":
                data = self._read_json_body(max_bytes=20_000)
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid_json"})
                    return
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                c = db.set_contact_blacklist(
                    phone=str(data.get("phone") or "").strip(),
                    blacklisted=bool(data.get("blacklisted", True)),
                    reason=str(data.get("reason") or "").strip(),
                    user_id=auth_uid,
                    full_name=str(data.get("full_name") or "").strip(),
                )
                if not c:
                    self._send_json(400, {"ok": False, "error": "invalid_phone"})
                    return
                self._send_json(200, {"ok": True, "contact": c})
                return

            if path_only == "/api/territory-referral":
                data = self._read_json_body(max_bytes=20_000)
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid_json"})
                    return
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                try:
                    fsbo_id = int(data.get("fsbo_id") or 0)
                except (TypeError, ValueError):
                    fsbo_id = 0
                note = str(data.get("note") or "").strip()[:400]
                lead = db.get_fsbo_lead(fsbo_id) if fsbo_id > 0 else None
                if not lead:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                req_agent = db.get_agent(auth_uid) or {}
                req_name = (req_agent.get("full_name") or "").strip() or f"Danışman {auth_uid}"
                req_phone = (req_agent.get("phone") or "").strip()

                owner = db.get_region_owner_info(str(lead.get("district") or ""))
                targets: List[int] = []
                target_name = ""
                if owner and int(owner["telegram_user_id"]) != auth_uid:
                    targets = [int(owner["telegram_user_id"])]
                    target_name = owner["full_name"]
                else:
                    assigned_to = int(lead.get("assigned_to") or 0)
                    if assigned_to and assigned_to != auth_uid:
                        ag = db.get_agent(assigned_to) or {}
                        targets = [assigned_to]
                        target_name = (ag.get("full_name") or "").strip() or f"Danışman {assigned_to}"
                    else:
                        targets = [int(a) for a in settings.admin_ids if int(a) != auth_uid] or [
                            int(a) for a in settings.admin_ids
                        ]
                        target_name = "Ofis Yönetimi"

                from html import escape as _he

                price_str = f"{int(lead.get('price') or 0):,}".replace(",", ".") + " TL" if lead.get("price") else "Belirtilmemiş"
                msg_lines = [
                    "🤝 <b>Bölge Dışı Bilgi / Ortak İşlem Talebi</b>",
                    "",
                    f"👤 <b>Talep Eden:</b> {_he(req_name)}" + (f" ({_he(req_phone)})" if req_phone else ""),
                    f"🏠 <b>İlan #{fsbo_id}:</b> {_he(str(lead.get('title') or 'FSBO İlanı'))}",
                    f"📍 <b>Bölge:</b> {_he(str(lead.get('district') or '-'))} • 💰 <b>{price_str}</b>",
                ]
                if note:
                    msg_lines.append(f"📝 <b>Not:</b> {_he(note)}")
                msg_lines.append("")
                msg_lines.append("💡 Müşteri bu bölge/ilan hakkında bilgi istiyor. Lütfen ekip arkadaşınızla iletişime geçin.")
                msg_text = "\n".join(msg_lines)

                sent = 0
                if office_app and loop and not loop.is_closed():
                    for tid in targets:
                        try:
                            asyncio.run_coroutine_threadsafe(
                                office_app.bot.send_message(chat_id=tid, text=msg_text, parse_mode="HTML"),
                                loop,
                            )
                            sent += 1
                        except Exception as exc:
                            logger.warning("Bölge yönlendirme bildirimi gönderilemedi (%s): %s", tid, exc)

                self._send_json(
                    200,
                    {
                        "ok": True,
                        "notified_name": target_name,
                        "notified_count": sent,
                    },
                )
                return

            if path_only.startswith("/api/listings/") and path_only.endswith("/studio"):
                parts = [p for p in path_only.split("/") if p]
                try:
                    prop_id = int(parts[2])
                except (ValueError, IndexError):
                    self._send_json(400, {"ok": False, "error": "bad_id"})
                    return
                data = self._read_json_body() or {}
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                prop = db.get_property(prop_id)
                if not prop:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                fmt = str(data.get("format") or "story")
                theme = str(data.get("theme") or "editorial_dark")
                photos = [m for m in db.get_property_media(prop_id) if m.get("media_type") == "photo"]
                if not photos:
                    self._send_json(400, {"ok": False, "error": "no_photos"})
                    return
                if not office_app:
                    self._send_json(503, {"ok": False, "error": "bot_unavailable"})
                    return

                async def _make_and_send() -> None:
                    import shutil
                    from services.content_generator import generate_social_pack
                    from services.media_generator import generate_branded_image
                    from services.telegram_media import cleanup_paths, download_media_to_temp

                    tmp_dir, downloaded = await download_media_to_temp(office_app.bot, [photos[0]])
                    if not downloaded:
                        return
                    try:
                        out_path = generate_branded_image(prop, downloaded[0][1], format_type=fmt, theme=theme)
                        pack = generate_social_pack(prop)
                        await office_app.bot.send_photo(
                            chat_id=auth_uid,
                            photo=out_path.read_bytes(),
                            caption=f"🎨 <b>{prop['code']} — {fmt.upper()} Hazır!</b>\n\n{pack['instagram'][:750]}",
                            parse_mode=ParseMode.HTML,
                        )
                        cleanup_paths(out_path)
                    finally:
                        shutil.rmtree(tmp_dir, ignore_errors=True)

                asyncio.run_coroutine_threadsafe(_make_and_send(), loop)
                self._send_json(200, {"ok": True, "message": "Görsel hazırlanıp Telegram sohbetinize gönderiliyor!"})
                return

            if path_only == "/api/requests":
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid_json"})
                    return
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                if not str(data.get("client_name") or "").strip():
                    self._send_json(400, {"ok": False, "error": "client_name_required"})
                    return
                req_row = db.add_client_request(
                    {
                        "telegram_user_id": auth_uid,
                        "created_by": auth_uid,
                        "client_name": str(data["client_name"]).strip()[:80],
                        "phone": str(data.get("phone") or "")[:30],
                        "listing_type": data.get("listing_type") or "satilik",
                        "property_type": data.get("property_type") or "Daire",
                        "city": data.get("city") or settings.office_city,
                        "district": data.get("district") or "Merkez",
                        "neighborhood": normalize_neighborhood(str(data.get("neighborhood") or "")),
                        "rooms": str(data.get("rooms") or ""),
                        "max_price": int(data.get("max_price") or 0),
                        "notes": str(data.get("notes") or ""),
                        "source": "mini_app",
                    }
                )
                self._send_json(200, {"ok": True, "item": req_row})
                return

            if path_only.startswith("/api/requests/") and path_only.endswith("/close"):
                parts = [p for p in path_only.split("/") if p]
                try:
                    req_id = int(parts[2])
                except (ValueError, IndexError):
                    self._send_json(400, {"ok": False, "error": "bad_id"})
                    return
                data = self._read_json_body() or {}
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                db.close_client_request(req_id)
                self._send_json(200, {"ok": True})
                return

            if path_only.startswith("/api/seller-leads/") and path_only.endswith("/action"):
                parts = [p for p in path_only.split("/") if p]
                try:
                    lead_id = int(parts[2])
                except (ValueError, IndexError):
                    self._send_json(400, {"ok": False, "error": "bad_id"})
                    return
                data = self._read_json_body() or {}
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                lead = db.get_seller_lead(lead_id)
                if not lead:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                action = str(data.get("action") or "close")
                if action == "convert":
                    parsed_d = parse_location_text(lead.get("district") or "")
                    prop = db.add_property(
                        {
                            "listing_type": lead.get("listing_type") or "satilik",
                            "property_type": normalize_property_type(lead.get("details") or ""),
                            "city": parsed_d.get("city") or settings.office_city,
                            "district": parsed_d.get("district") or (lead.get("district") or "Merkez"),
                            "neighborhood": parsed_d.get("neighborhood") or "",
                            "title": f"{lead['name']} — {lead.get('district') or 'Kütahya'}"[:120],
                            "description": lead.get("details") or "",
                            "owner_name": lead.get("name") or "",
                            "owner_phone": lead.get("phone") or "",
                            "created_by": auth_uid,
                        }
                    )
                    db.update_seller_lead_status(lead_id, "kapali")
                    self._send_json(200, {"ok": True, "property": prop})
                    return
                db.update_seller_lead_status(lead_id, "kapali")
                self._send_json(200, {"ok": True})
                return

            if path_only == "/api/fsbo-check":
                data = self._read_json_body(max_bytes=500_000)
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid_json"})
                    return
                auth_uid = self._authorize(int(data.get("telegram_user_id") or 0))
                if auth_uid is None:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                if auth_uid < 0:
                    self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                    return
                items = data.get("items") or []
                if not isinstance(items, list):
                    self._send_json(400, {"ok": False, "error": "invalid_items"})
                    return
                prep_chk: List[Dict[str, Any]] = []
                for raw_item in items[:120]:
                    norm_url = normalize_listing_url(str(raw_item.get("url") or ""))
                    _, eid = extract_portal_and_id(norm_url) if norm_url else ("", "")
                    prep_chk.append(
                        {
                            "url": norm_url,
                            "external_id": str(raw_item.get("external_id") or eid),
                        }
                    )
                self._send_json(200, {"ok": True, "results": db.check_fsbo_archive_status(prep_chk)})
                return

            if path_only not in ("/api/fsbo-ingest", "/api/review-listings"):
                self._send_json(404, {"ok": False, "error": "not_found"})
                return

            api_key = self.headers.get("X-Api-Key", "").strip()
            if api_key != settings.ingest_api_key:
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return

            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(min(length, 1_000_000))
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                self._send_json(400, {"ok": False, "error": "invalid_json"})
                return

            uid = int(data.get("telegram_user_id") or 0)
            if uid and not (db.is_admin(uid) or uid in db.get_approved_agent_ids()):
                self._send_json(403, {"ok": False, "error": "agent_not_approved"})
                return

            items = data.get("items") or []
            if not isinstance(items, list) or not items:
                self._send_json(400, {"ok": False, "error": "empty_items"})
                return

            prepared: List[Dict[str, Any]] = []
            for raw_item in items[:60]:
                norm_url = normalize_listing_url(str(raw_item.get("url") or ""))
                if not norm_url:
                    continue
                low_u = norm_url.lower()
                if "sahibinden.com/" in low_u and ("/ilan/" in low_u or "/listing/" in low_u):
                    if not (
                        "/ilan/emlak-" in low_u
                        or "/listing/real-estate-" in low_u
                        or "/listing/emlak-" in low_u
                    ):
                        continue
                portal, ext_id = extract_portal_and_id(norm_url)
                c_id = int(raw_item.get("sahibinden_city_id") or 0)
                t_id = int(raw_item.get("sahibinden_town_id") or 0)
                n_id = int(raw_item.get("sahibinden_neighborhood_id") or 0)
                raw_loc = str(raw_item.get("location_text") or "")[:120]
                loc_resolved = db.resolve_location_two_layer(raw_loc, c_id, t_id, n_id)
                clean_loc = " / ".join(
                    p for p in (loc_resolved.get("city"), loc_resolved.get("district"), loc_resolved.get("neighborhood")) if p
                ) or raw_loc
                is_inactive = bool(raw_item.get("is_inactive"))
                prepared.append(
                    {
                        "url": norm_url,
                        "portal": raw_item.get("portal") or portal,
                        "external_id": str(raw_item.get("external_id") or ext_id),
                        "title": str(raw_item.get("title") or ("" if is_inactive else guess_title_from_url(norm_url)))[:160],
                        "is_inactive": is_inactive,
                        "price": int(raw_item.get("price") or 0),
                        "gross_sqm": int(raw_item.get("gross_sqm") or 0),
                        "net_sqm": int(raw_item.get("net_sqm") or 0),
                        "location_text": clean_loc[:120],
                        "sahibinden_city_id": c_id,
                        "sahibinden_town_id": t_id,
                        "sahibinden_neighborhood_id": n_id,
                        "lat": float(raw_item.get("lat") or 0),
                        "lng": float(raw_item.get("lng") or 0),
                        "building_age": str(raw_item.get("building_age") or "")[:30],
                        "in_site": 1 if int(raw_item.get("in_site") or 0) else 0,
                        "builder_name": str(raw_item.get("builder_name") or "")[:60],
                        "description": str(raw_item.get("description") or "")[:1800],
                        "listing_date": str(raw_item.get("listing_date") or "")[:40],
                        "specs_text": str(raw_item.get("specs_text") or "")[:260],
                        "photo_url": str(raw_item.get("photo_url") or "")[:400],
                        "photo_urls": raw_item.get("photo_urls") or [],
                        "advertiser_name": str(raw_item.get("advertiser_name") or "")[:100],
                        "advertiser_phone": str(raw_item.get("advertiser_phone") or "")[:40],
                        "seller_type": str(raw_item.get("seller_type") or "")[:40],
                        "added_by": uid,
                    }
                )

            res = db.upsert_fsbo_batch(prepared)
            target_id = uid or (settings.admin_ids[0] if settings.admin_ids else 0)
            if office_app and target_id:
                asyncio.run_coroutine_threadsafe(
                    _notify_ingested(
                        office_app,
                        target_id,
                        res["added_items"],
                        res["updated_items"],
                        res["skipped"],
                    ),
                    loop,
                )

            agency_added = sum(1 for x in res["added_items"] if db.is_agency_item(x))
            fsbo_added = len(res["added_items"]) - agency_added
            self._send_json(
                200,
                {
                    "ok": True,
                    "added": len(res["added_items"]),
                    "fsbo_added": fsbo_added,
                    "agency_added": agency_added,
                    "updated": len(res["updated_items"]),
                    "skipped": res["skipped"],
                },
            )

    server = ThreadingHTTPServer(("0.0.0.0", settings.ingest_port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="ingest-http")
    thread.start()
    logger.info("Tarayıcı eklentisi API sunucusu port %s üzerinde çalışıyor!", settings.ingest_port)
    return server
