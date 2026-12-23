from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse, urlunparse

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.constants import ParseMode

from config import BASE_DIR, settings
from database import db
from services.formatting import format_price

logger = logging.getLogger(__name__)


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
        return "İncelenecek İlan"
    slug = re.sub(r"-\d{7,12}$", "", parts[-1])
    words = [w.capitalize() for w in slug.split("-") if w]
    return " ".join(words)[:110] or "İncelenecek İlan"


def build_review_channel_caption(item: Dict[str, Any], badge_line: str = "") -> str:
    price_str = format_price(item["price"]) if item.get("price") else "-"
    seller_badge = f" ({item['seller_type']})" if item.get("seller_type") else ""
    ext_str = f" | No: <code>{item['external_id']}</code>" if item.get("external_id") else ""
    lines = [
        f"🔍 <b>İlan #{item['id']}</b> ({str(item.get('portal') or 'sahibinden').capitalize()}{ext_str})",
        f"📌 <b>{item['title']}</b>",
        f"💰 Fiyat: <b>{price_str}</b>",
        f"📍 Konum: {item.get('location_text') or '-'}",
        f"📐 {item.get('specs_text') or '-'} | 🗓 {item.get('listing_date') or '-'}",
        f"👤 Yayınlayan: <b>{item.get('advertiser_name') or '-'}</b>{seller_badge}",
        f"📞 Telefon: <code>{item.get('advertiser_phone') or '-'}</code>",
        f"🔗 {item['url']}",
    ]
    if badge_line:
        lines.append(f"\n{badge_line}")
    return "\n".join(lines)


def build_review_channel_kb(rev_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📞 Ara (Bilgileri Önüme Getir)", callback_data=f"chrev:call:{rev_id}")],
            [
                InlineKeyboardButton("⏭ Pas Geç", callback_data=f"chrev:skip:{rev_id}"),
                InlineKeyboardButton("🏢 Emlak Ofisi İşaretle", callback_data=f"chrev:agency:{rev_id}"),
            ],
            [InlineKeyboardButton("⏰ FSBO Takibe Al", callback_data=f"chrev:fsbo:{rev_id}")],
        ]
    )


def _get_item_photo_urls(item: Dict[str, Any]) -> List[str]:
    raw_json = item.get("photo_urls_json") or "[]"
    try:
        urls = [str(u).strip() for u in json.loads(raw_json) if str(u).strip().startswith("http")]
    except Exception:
        urls = []
    if not urls and str(item.get("photo_url") or "").strip().startswith("http"):
        urls = [str(item["photo_url"]).strip()]
    return urls[:10]


async def post_review_item_to_channel(bot, item: Dict[str, Any]) -> None:
    if not settings.review_channel_id:
        return
    caption = build_review_channel_caption(item)
    kb = build_review_channel_kb(int(item["id"]))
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
        logger.warning("İnceleme kanalına ilan gönderilemedi: %s", exc)


async def _notify_ingested(
    office_app,
    target_id: int,
    added_items: List[Dict[str, Any]],
    updated_items: List[Dict[str, Any]],
    skipped: int,
) -> None:
    if not office_app or not target_id:
        return
    if not added_items and not updated_items and skipped:
        try:
            await office_app.bot.send_message(
                chat_id=target_id,
                text=f"ℹ️ Tarayıcıdan gönderilen <b>{skipped}</b> ilan zaten inceleme havuzunda kayıtlıydı.",
                parse_mode=ParseMode.HTML,
            )
        except Exception as exc:
            logger.warning("İngest bildirimi gönderilemedi: %s", exc)
        return

    lines: List[str] = []
    if added_items:
        lines.append(f"🔍 <b>Tarayıcıdan {len(added_items)} Yeni İncelenecek İlan Geldi!</b>")
    if updated_items:
        lines.append(f"🔄 <b>{len(updated_items)} İlanın İletişim / Detay Bilgisi Güncellendi!</b>")
    if skipped:
        lines.append(f"<i>({skipped} mükerrer ilan otomatik atlandı)</i>")
    lines.append("")
    buttons: List[List[InlineKeyboardButton]] = []
    combined = added_items + updated_items
    for item in combined[:8]:
        price_str = format_price(item["price"]) if item.get("price") else "-"
        contact_bits = " | ".join(
            x for x in [item.get("advertiser_name"), item.get("advertiser_phone")] if x
        )
        extra = f" | 👤 {contact_bits}" if contact_bits else ""
        lines.append(f"• <b>{item['title'][:50]}</b> — {price_str}{extra}")
        buttons.append(
            [InlineKeyboardButton(f"🔍 İncele: {item['title'][:34]}", callback_data=f"rev:view:{item['id']}")]
        )
    if len(combined) > 8:
        lines.append(f"<i>...ve {len(combined) - 8} ilan daha</i>")
    buttons.append([InlineKeyboardButton("📋 Tüm İncelenecek İlanlar", callback_data="menu:review")])

    if settings.review_channel_id:
        for item in added_items:
            await post_review_item_to_channel(office_app.bot, item)

    try:
        await office_app.bot.send_message(
            chat_id=target_id,
            text="\n".join(lines),
            reply_markup=InlineKeyboardMarkup(buttons),
            parse_mode=ParseMode.HTML,
        )
    except Exception as exc:
        logger.warning("İngest bildirimi gönderilemedi: %s", exc)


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
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Api-Key")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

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
            elif path_only == "/api/swipe-cards":
                api_key = self.headers.get("X-Api-Key", "").strip()
                if api_key != settings.ingest_api_key:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                from urllib.parse import parse_qs, urlparse as _up
                qs = parse_qs(_up(self.path).query)
                uid = int((qs.get("uid") or ["0"])[0] or 0)
                nb_filter = ((qs.get("nb") or [""])[0] or "").strip()
                tab = ((qs.get("tab") or ["cards"])[0] or "cards").strip()
                focus = ((qs.get("focus") or ["all"])[0] or "all").strip()

                if tab == "recall":
                    raw_leads = db.list_fsbo_leads(only_due=False, limit=150)
                    raw_leads = [x for x in raw_leads if x.get("status") in ("tekrar_ara", "ulasilamadi", "yeni")]
                    allowed, meta = db.filter_items_for_agent(uid, raw_leads, "district", {"tekrar_ara", "ulasilamadi", "yeni"})
                    items_out = [
                        {
                            "id": x["id"],
                            "source": "recall",
                            "title": x.get("owner_name") or "FSBO Kaydı",
                            "price": x.get("price") or 0,
                            "location_text": x.get("district") or "",
                            "specs_text": f"Durum: {x.get('status')} | Not: {x.get('notes') or '-'}",
                            "advertiser_name": x.get("owner_name") or "",
                            "advertiser_phone": x.get("phone") or "",
                            "listing_date": (x.get("next_call_at") or "")[:10],
                            "url": x.get("listing_url") or "",
                            "photo_url": x.get("photo_url") or "",
                        }
                        for x in allowed
                    ]
                elif tab == "agency":
                    raw_agency = db.list_review_listings(status="emlak_ofisi", limit=100)
                    items_out = [{**x, "source": "agency"} for x in raw_agency]
                    meta = {"restricted_to_own": False}
                else:
                    raw_items = db.list_review_listings(status="yeni", limit=150) + db.list_review_listings(status="inceleniyor", limit=150)
                    seen_ids = set()
                    dedup_items = []
                    for x in raw_items:
                        if x["id"] not in seen_ids:
                            seen_ids.add(x["id"])
                            dedup_items.append(x)
                    non_agency = [x for x in dedup_items if not db.is_agency_item(x)]
                    allowed, meta = db.filter_items_for_agent(uid, non_agency, "location_text", {"yeni", "inceleniyor"})
                    items_out = [{**x, "source": "review"} for x in allowed]

                for it in items_out:
                    it["matched_requests"] = db.match_fsbo_with_requests(it, flex_ratio=0.15)

                def _matches_focus(it: Dict[str, Any]) -> bool:
                    if focus == "all":
                        return True
                    blob = f"{it.get('title', '')} {it.get('specs_text', '')} {it.get('url', '')}".lower()
                    if focus == "takas":
                        return "takas" in blob
                    if focus == "acil":
                        return any(w in blob for w in ("acil", "kelepir", "fırsat", "firsat"))
                    if focus == "satilik":
                        return "satilik" in blob or "satılık" in blob
                    if focus == "kiralik":
                        return "kiralik" in blob or "kiralık" in blob
                    if focus == "talep_eslesen":
                        return bool(it.get("matched_requests"))
                    return True

                nbs = sorted({(x.get("location_text") or "").split("/")[-1].strip() for x in items_out if x.get("location_text")})
                items_out = [x for x in items_out if _matches_focus(x)]
                if nb_filter:
                    items_out = [x for x in items_out if nb_filter.lower() in (x.get("location_text") or "").lower()]
                self._send_json(200, {"ok": True, "items": items_out[:50], "neighborhoods": nbs, "restricted_to_own": bool(meta.get("restricted_to_own"))})
            else:
                self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:
            path_only = self.path.rstrip("/")
            if path_only == "/api/swipe-action":
                api_key = self.headers.get("X-Api-Key", "").strip()
                if api_key != settings.ingest_api_key:
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    data = json.loads(self.rfile.read(min(length, 50_000)).decode("utf-8"))
                    rev_id = int(data["id"])
                    action = data["action"]
                    source = (data.get("source") or "review").strip()
                    days_param = int(data.get("days") or 0)
                    note_param = (data.get("note") or "").strip()
                    uid = int(data.get("telegram_user_id") or 0)
                except Exception:
                    self._send_json(400, {"ok": False, "error": "bad_request"})
                    return
                if source == "recall":
                    from services.fsbo_scripts import reminder_iso_from_days
                    if action == "contacted":
                        fsbo_status, days = "gorusuldu", days_param or 15
                    elif action == "unreachable":
                        fsbo_status, days = "ulasilamadi", days_param or 1
                    else:
                        fsbo_status = "tekrar_ara"
                        days = days_param or (3 if action == "recall_3d" else 7 if action == "recall_7d" else 25 if action == "recall_expire" else 1)
                    db.update_fsbo_lead_action(rev_id, fsbo_status, reminder_iso_from_days(days), note_param)
                    self._send_json(200, {"ok": True})
                    return
                it = db.get_review_listing(rev_id)
                if not it:
                    self._send_json(404, {"ok": False, "error": "not_found"})
                    return
                if action == "restore_fsbo":
                    db.upsert_review_listing({**it, "seller_type": "Sahibinden"})
                    db.update_review_listing_status(rev_id, "yeni", assigned_to=uid)
                elif action == "skip":
                    db.update_review_listing_status(rev_id, "uygun_degil", assigned_to=uid)
                elif action == "agency":
                    db.upsert_review_listing({**it, "seller_type": "Emlak Ofisi / Firma"})
                    db.update_review_listing_status(rev_id, "emlak_ofisi", assigned_to=uid)
                elif action in ("contacted", "unreachable", "recall", "recall_3d", "recall_7d", "recall_expire", "fsbo") and not db.is_agency_item(it):
                    from services.fsbo_scripts import reminder_iso_from_days
                    if action == "contacted":
                        fsbo_status = "gorusuldu"
                        rev_status = "iletisime_gecildi"
                        days = days_param or 15
                    elif action == "unreachable":
                        fsbo_status = "ulasilamadi"
                        rev_status = "ulasilamadi"
                        days = days_param or 1
                    elif action in ("recall", "recall_3d", "recall_7d", "recall_expire"):
                        fsbo_status = "tekrar_ara"
                        rev_status = "yeniden_arama"
                        days = days_param or (3 if action == "recall_3d" else 7 if action == "recall_7d" else 25 if action == "recall_expire" else 1)
                    else:
                        fsbo_status = "yeni"
                        rev_status = "fsbo_aktarildi"
                        days = days_param or 15
                    note_text = f"Mini App ({action}) #{rev_id}" + (f" — {note_param}" if note_param else "")
                    db.add_fsbo_lead(
                        {
                            "created_by": uid,
                            "assigned_to": uid,
                            "owner_name": it.get("advertiser_name") or it["title"][:45],
                            "phone": it.get("advertiser_phone") or "",
                            "district": it.get("location_text") or "Kütahya / Merkez",
                            "property_type": "Daire",
                            "price": int(it.get("price") or 0),
                            "listing_url": it["url"],
                            "photo_url": it.get("photo_url") or "",
                            "next_call_at": reminder_iso_from_days(days),
                            "status": fsbo_status,
                            "notes": note_text,
                        }
                    )
                    db.update_review_listing_status(rev_id, rev_status, assigned_to=uid)
                self._send_json(200, {"ok": True})
                return

            if path_only != "/api/review-listings":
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
                portal, ext_id = extract_portal_and_id(norm_url)
                prepared.append(
                    {
                        "url": norm_url,
                        "portal": raw_item.get("portal") or portal,
                        "external_id": str(raw_item.get("external_id") or ext_id),
                        "title": str(raw_item.get("title") or guess_title_from_url(norm_url))[:160],
                        "price": int(raw_item.get("price") or 0),
                        "location_text": str(raw_item.get("location_text") or "")[:120],
                        "listing_date": str(raw_item.get("listing_date") or "")[:40],
                        "specs_text": str(raw_item.get("specs_text") or "")[:120],
                        "photo_url": str(raw_item.get("photo_url") or "")[:400],
                        "photo_urls": raw_item.get("photo_urls") or [],
                        "advertiser_name": str(raw_item.get("advertiser_name") or "")[:100],
                        "advertiser_phone": str(raw_item.get("advertiser_phone") or "")[:40],
                        "seller_type": str(raw_item.get("seller_type") or "")[:40],
                        "added_by": uid,
                    }
                )

            res = db.upsert_review_listings_batch(prepared)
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

            self._send_json(
                200,
                {
                    "ok": True,
                    "added": len(res["added_items"]),
                    "updated": len(res["updated_items"]),
                    "skipped": res["skipped"],
                },
            )

    server = ThreadingHTTPServer(("0.0.0.0", settings.ingest_port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="ingest-http")
    thread.start()
    logger.info("Tarayıcı eklentisi API sunucusu port %s üzerinde çalışıyor!", settings.ingest_port)
    return server
