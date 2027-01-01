from __future__ import annotations

from urllib.parse import parse_qs, urlparse
from typing import Any, Dict, List

from config import settings
from services.normalizer import normalize_neighborhood, normalize_property_type, parse_location_text
from services.server.common import _facade_db, _facade_media_dir


def handle_crm_get(handler: Any, path_only: str, qs: Dict[str, List[str]]) -> bool:
    db = _facade_db()
    MEDIA_DIR = _facade_media_dir()
    if path_only == "/api/requests" or path_only.startswith("/api/requests/"):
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
        if len(parts) == 4 and parts[3] == "matches":
            try:
                req_id = int(parts[2])
            except ValueError:
                handler._send_json(400, {"ok": False, "error": "bad_id"})
                return True
            req_obj = db.get_client_request(req_id)
            if not req_obj:
                handler._send_json(404, {"ok": False, "error": "not_found"})
                return True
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
                            "gross_sqm": int(f.get("gross_sqm") or 0),
                            "net_sqm": int(f.get("net_sqm") or 0),
                            "url": f.get("listing_url") or "",
                        }
                    )
            handler._send_json(200, {"ok": True, "request": req_obj, "properties": matched_props[:25], "fsbo": matched_fsbo[:25]})
            return True
        reqs = db.list_client_requests(limit=60)
        for r in reqs:
            r["matched_count"] = len(db.find_matching_properties(r))
        handler._send_json(200, {"ok": True, "items": reqs})
        return True
    if path_only == "/api/seller-leads":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        leads = db.list_seller_leads(only_open=True, limit=60)
        handler._send_json(200, {"ok": True, "items": leads})
        return True
    if path_only == "/api/office-overview":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        stats = db.get_stats()
        pub = db.get_publish_stats()
        tasks = db.list_photo_tasks(auth_uid)
        weekly = db.get_weekly_performance(days=7)
        handler._send_json(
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
        return True
    if path_only == "/api/contacts":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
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
        handler._send_json(200, res)
        return True
    if path_only == "/api/contacts/detail":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        phone_q = ((qs.get("phone") or [""])[0] or "").strip()
        res = db.get_contact_detail_by_phone(phone_q, user_id=auth_uid)
        handler._send_json(200 if res.get("ok") else 400, res)
        return True
    if path_only == "/api/publish-stats":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
    return False



def handle_crm_post(handler: Any, path_only: str) -> bool:
    db = _facade_db()
    MEDIA_DIR = _facade_media_dir()
    if path_only == "/api/contacts":
        data = handler._read_json_body(max_bytes=20_000)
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
        c = db.upsert_contact(
            phone=str(data.get("phone") or "").strip(),
            full_name=str(data.get("full_name") or "").strip(),
            role_tag=str(data.get("role_tag") or "other").strip(),
            notes=str(data.get("notes") or "").strip(),
            created_by=auth_uid,
        )
        if not c:
            handler._send_json(400, {"ok": False, "error": "invalid_phone"})
            return True
        handler._send_json(200, {"ok": True, "contact": c})
        return True
    
    if path_only == "/api/contacts/blacklist":
        data = handler._read_json_body(max_bytes=20_000)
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
        c = db.set_contact_blacklist(
            phone=str(data.get("phone") or "").strip(),
            blacklisted=bool(data.get("blacklisted", True)),
            reason=str(data.get("reason") or "").strip(),
            user_id=auth_uid,
            full_name=str(data.get("full_name") or "").strip(),
        )
        if not c:
            handler._send_json(400, {"ok": False, "error": "invalid_phone"})
            return True
        handler._send_json(200, {"ok": True, "contact": c})
        return True
    if path_only == "/api/requests":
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
        if not str(data.get("client_name") or "").strip():
            handler._send_json(400, {"ok": False, "error": "client_name_required"})
            return True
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
                "min_sqm": max(0, int(data.get("min_sqm") or 0)),
                "max_sqm": max(0, int(data.get("max_sqm") or 0)),
                "sqm_mode": str(data.get("sqm_mode") or "net").strip().lower(),
                "max_price": int(data.get("max_price") or 0),
                "notes": str(data.get("notes") or ""),
                "source": "mini_app",
            }
        )
        handler._send_json(200, {"ok": True, "item": req_row})
        return True
    
    if path_only.startswith("/api/requests/") and path_only.endswith("/close"):
        parts = [p for p in path_only.split("/") if p]
        try:
            req_id = int(parts[2])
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
        db.close_client_request(req_id)
        handler._send_json(200, {"ok": True})
        return True
    
    if path_only.startswith("/api/seller-leads/") and path_only.endswith("/action"):
        parts = [p for p in path_only.split("/") if p]
        try:
            lead_id = int(parts[2])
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
        lead = db.get_seller_lead(lead_id)
        if not lead:
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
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
            handler._send_json(200, {"ok": True, "property": prop})
            return True
        db.update_seller_lead_status(lead_id, "kapali")
        handler._send_json(200, {"ok": True})
        return True
    return False
