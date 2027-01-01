from __future__ import annotations

import asyncio
import base64
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import logging
from typing import Any, Dict, List, Optional

from telegram.constants import ParseMode

from config import settings
from services.hook_extractor import extract_listing_hooks
from services.market_analytics import build_market_benchmarks, evaluate_item_vs_market, extract_sqm_info
from services.normalizer import normalize_property_type, rooms_match, tr_norm
from services.server.common import _facade_db, _facade_media_dir, build_public_media_url
from services.telegram_media import archive_and_cleanup_staged_media, normalize_image_bytes


logger = logging.getLogger(__name__)


def handle_listings_get(handler: Any, path_only: str, qs: Dict[str, List[str]]) -> bool:
    db = _facade_db()
    MEDIA_DIR = _facade_media_dir()
    if path_only.startswith("/media/prop/"):
        try:
            media_id = int(path_only.split("/")[-1])
        except ValueError:
            handler._send_json(400, {"ok": False, "error": "bad_media_id"})
            return True
        row = db.get_media_by_id(media_id)
        if not row:
            handler._send_json(404, {"ok": False, "error": "media_not_found"})
            return True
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
            handler._send_json(404, {"ok": False, "error": "media_bytes_unavailable"})
            return True
        ctype = "video/mp4" if row.get("media_type") == "video" else "image/jpeg"
        handler.send_response(200)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(img_bytes)))
        handler.send_header("Cache-Control", "public, max-age=3600")
        handler.end_headers()
        handler.wfile.write(img_bytes)
        return True
    if path_only == "/api/listings" or path_only.startswith("/api/listings/"):
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        parts = [p for p in path_only.split("/") if p]
        if len(parts) == 4 and parts[3] == "texts":
            try:
                prop_id = int(parts[2])
            except ValueError:
                handler._send_json(400, {"ok": False, "error": "bad_id"})
                return True
            prop = db.get_property(prop_id)
            if not prop:
                handler._send_json(404, {"ok": False, "error": "not_found"})
                return True
            from services.content_generator import generate_social_pack
            req_lang = ((qs.get("lang") or ["tr"])[0] or "tr").strip().lower()
            pack = generate_social_pack(prop, lang=req_lang)
            handler._send_json(200, {"ok": True, "lang": req_lang, "pack": pack})
            return True
        if len(parts) == 3:
            try:
                prop_id = int(parts[2])
            except ValueError:
                handler._send_json(400, {"ok": False, "error": "bad_id"})
                return True
            prop = db.get_property(prop_id)
            if not prop:
                handler._send_json(404, {"ok": False, "error": "not_found"})
                return True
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
            handler._send_json(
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
            return True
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
        handler._send_json(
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
        return True
    return False


def handle_listings_patch(handler: Any, path_only: str) -> bool:
    db = _facade_db()
    parts = [p for p in path_only.split("/") if p]
    if len(parts) != 3 or parts[0] != "api" or parts[1] != "listings":
        handler._send_json(404, {"ok": False, "error": "not_found"})
        return True
    try:
        prop_id = int(parts[2])
    except ValueError:
        handler._send_json(400, {"ok": False, "error": "bad_id"})
        return True
    data = handler._read_json_body()
    if data is None:
        handler._send_json(400, {"ok": False, "error": "invalid_json"})
        return True
    auth_uid = handler._authorize(int(data.get("telegram_user_id") or 0))
    if auth_uid is None:
        handler._send_json(401, {"ok": False, "error": "unauthorized"})
        return True
    if auth_uid < 0:
        handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
        return True
    prop = db.get_property(prop_id)
    if not prop:
        handler._send_json(404, {"ok": False, "error": "not_found"})
        return True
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
        handler._send_json(400, {"ok": False, "error": "no_fields"})
        return True
    updated = db.update_property_fields(prop_id, allowed_patch)
    handler._send_json(200, {"ok": True, "item": updated})
    return True



def handle_listings_post(handler: Any, path_only: str, office_app: Any, loop: asyncio.AbstractEventLoop) -> bool:
    db = _facade_db()
    MEDIA_DIR = _facade_media_dir()
    if path_only == "/api/listings":
        data = handler._read_json_body()
        if data is None:
            handler._send_json(400, {"ok": False, "error": "invalid_json"})
            return True
        auth_uid = handler._authorize(int(data.get("telegram_user_id") or 0))
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        if not str(data.get("title") or "").strip():
            handler._send_json(400, {"ok": False, "error": "title_required"})
            return True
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
        handler._send_json(200, {"ok": True, "item": prop})
        return True
    
    if path_only.startswith("/api/listings/") and path_only.endswith("/delete") and len([p for p in path_only.split("/") if p]) == 4:
        parts = [p for p in path_only.split("/") if p]
        try:
            prop_id = int(parts[2])
        except ValueError:
            handler._send_json(400, {"ok": False, "error": "bad_id"})
            return True
        data = handler._read_json_body(max_bytes=50_000) or {}
        auth_uid = handler._authorize(int(data.get("telegram_user_id") or 0))
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        prop = db.get_property(prop_id)
        if not prop:
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        if db.is_admin(auth_uid):
            import shutil as _shutil
            deleted = db.delete_property(prop_id)
            if deleted:
                pdir = MEDIA_DIR / deleted["code"]
                if pdir.exists():
                    _shutil.rmtree(pdir, ignore_errors=True)
            handler._send_json(200, {"ok": True, "mode": "deleted"})
        else:
            reason = str(data.get("reason") or "Mini App silme talebi")[:160]
            req_row = db.add_delete_request(prop_id, prop["code"], prop["title"], auth_uid, reason)
            handler._send_json(200, {"ok": True, "mode": "requested", "request_id": req_row["id"]})
        return True
    if path_only.startswith("/api/listings/") and path_only.endswith("/publish"):
        parts = [p for p in path_only.split("/") if p]
        try:
            prop_id = int(parts[2])
        except (ValueError, IndexError):
            handler._send_json(400, {"ok": False, "error": "bad_id"})
            return True
        data = handler._read_json_body()
        if data is None:
            handler._send_json(400, {"ok": False, "error": "invalid_json"})
            return True
        auth_uid = handler._authorize(int(data.get("telegram_user_id") or 0))
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        prop = db.get_property(prop_id)
        if not prop:
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        platforms = data.get("platforms") or ["instagram", "facebook", "whatsapp"]
        queued = db.enqueue_publish(prop_id, [str(p) for p in platforms])
        handler._send_json(200, {"ok": True, "queued": queued})
        return True
    
    if path_only.startswith("/api/listings/") and path_only.endswith("/photos"):
        parts = [p for p in path_only.split("/") if p]
        if len(parts) != 4:
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        try:
            prop_id = int(parts[2])
        except (ValueError, IndexError):
            handler._send_json(400, {"ok": False, "error": "bad_id"})
            return True
        data = handler._read_json_body(max_bytes=12_000_000)
        if data is None:
            handler._send_json(400, {"ok": False, "error": "invalid_json"})
            return True
        auth_uid = handler._authorize(int(data.get("telegram_user_id") or 0))
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        prop = db.get_property(prop_id)
        if not prop:
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        b64 = str(data.get("data_base64") or "").split(",")[-1].strip()
        if not b64:
            handler._send_json(400, {"ok": False, "error": "missing_image"})
            return True
        try:
            raw_bytes = base64.b64decode(b64)
        except Exception:
            handler._send_json(400, {"ok": False, "error": "bad_base64"})
            return True
        try:
            img_bytes = normalize_image_bytes(raw_bytes)
        except ValueError:
            handler._send_json(400, {"ok": False, "error": "invalid_image"})
            return True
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
        handler._send_json(200, {"ok": True, "media_id": mid, "public_url": build_public_media_url(mid)})
        return True
    
    if path_only.startswith("/api/listings/") and "/photos/" in path_only:
        parts = [p for p in path_only.split("/") if p]
        if len(parts) == 6 and parts[0] == "api" and parts[1] == "listings" and parts[3] == "photos" and parts[5] in ("cover", "delete"):
            try:
                prop_id = int(parts[2])
                media_id = int(parts[4])
            except ValueError:
                handler._send_json(400, {"ok": False, "error": "bad_id"})
                return True
            data = handler._read_json_body(max_bytes=50_000) or {}
            auth_uid = handler._authorize(int(data.get("telegram_user_id") or 0))
            if auth_uid is None:
                handler._send_json(401, {"ok": False, "error": "unauthorized"})
                return True
            if auth_uid < 0:
                handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
                return True
            prop = db.get_property(prop_id)
            item = db.get_media_item(media_id)
            if not prop or not item or int(item["property_id"]) != prop_id:
                handler._send_json(404, {"ok": False, "error": "not_found"})
                return True
            if parts[5] == "cover":
                db.set_cover_media(prop_id, media_id)
                handler._send_json(200, {"ok": True})
                return True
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
            handler._send_json(200, {"ok": True})
            return True
    if path_only.startswith("/api/listings/") and path_only.endswith("/studio"):
        parts = [p for p in path_only.split("/") if p]
        try:
            prop_id = int(parts[2])
        except (ValueError, IndexError):
            handler._send_json(400, {"ok": False, "error": "bad_id"})
            return True
        data = handler._read_json_body() or {}
        auth_uid = handler._authorize(int(data.get("telegram_user_id") or 0))
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        prop = db.get_property(prop_id)
        if not prop:
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        fmt = str(data.get("format") or "story")
        theme = str(data.get("theme") or "editorial_dark")
        photos = [m for m in db.get_property_media(prop_id) if m.get("media_type") == "photo"]
        if not photos:
            handler._send_json(400, {"ok": False, "error": "no_photos"})
            return True
        if not office_app:
            handler._send_json(503, {"ok": False, "error": "bot_unavailable"})
            return True
    
        async def _make_and_send() -> None:
            import shutil
            from services.content_generator import generate_social_pack
            from services.media_generator import generate_branded_image
            from services.telegram_media import cleanup_paths, download_media_to_temp
    
            tmp_dir, downloaded = await download_media_to_temp(office_app.bot, [photos[0]])
            if not downloaded:
                return True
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
        handler._send_json(200, {"ok": True, "message": "Görsel hazırlanıp Telegram sohbetinize gönderiliyor!"})
        return True
    return False
