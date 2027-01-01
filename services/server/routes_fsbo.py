from __future__ import annotations

import asyncio
import json
from urllib.parse import parse_qs, urlparse
import logging
from typing import Any, Dict, List, Optional

from telegram.constants import ParseMode

from config import settings
from services.fsbo_scripts import fsbo_status_label, reminder_iso_from_days
from services.hook_extractor import extract_listing_hooks
from services.market_analytics import extract_sqm_info
from services.neighborhood_graph import default_graph
from services.normalizer import (
    get_fsbo_missing_bits,
    normalize_listing_type,
    normalize_neighborhood,
    normalize_property_type,
    parse_location_text,
    tr_norm,
)
from services.server.common import (
    _facade_db,
    _facade_media_dir,
    _get_item_photo_urls,
    _item_matches_fsbo_filters,
    extract_portal_and_id,
    guess_title_from_url,
    normalize_listing_url,
)


logger = logging.getLogger(__name__)


def handle_fsbo_get(handler: Any, path_only: str, qs: Dict[str, List[str]]) -> bool:
    db = _facade_db()
    MEDIA_DIR = _facade_media_dir()
    if path_only == "/api/swipe-cards":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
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
                "zoning_status": x.get("zoning_status") or "",
                "kaks_emsal": x.get("kaks_emsal") or "",
                "gabari": x.get("gabari") or "",
                "deed_status": x.get("deed_status") or "",
                "ada_no": x.get("ada_no") or "",
                "parsel_no": x.get("parsel_no") or "",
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
    
        handler._send_json(200, {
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
        return True
    if path_only == "/api/fsbo-recommendations":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        src = ((qs.get("source") or [""])[0] or "").strip()
        srcs = [src] if src else db.get_agent_regions(auth_uid)
        if not srcs:
            srcs = ["Zafertepe"]
        claimed = db.get_other_agents_regions(auth_uid) if not db.is_admin(auth_uid) else []
        recs = default_graph.recommend_fsbo_targets(srcs, claimed)
        spill = default_graph.demand_spillover(srcs[0], threshold=0.65)
        handler._send_json(200, {"ok": True, "sources": srcs, "recommendations": recs, "spillover": spill})
        return True
    if path_only == "/api/missing-detail-links":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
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
        handler._send_json(200, {"ok": True, "mode": mode, "items": filtered[:60], "count": len(filtered)})
        return True
    return False



def handle_fsbo_post(handler: Any, path_only: str, office_app: Any, loop: asyncio.AbstractEventLoop) -> bool:
    import services.ingest_server as _facade
    db = _facade.db
    MEDIA_DIR = _facade_media_dir()
    if path_only == "/api/swipe-action":
        data = handler._read_json_body(max_bytes=50_000)
        if data is None:
            handler._send_json(400, {"ok": False, "error": "bad_request"})
            return True
        try:
            rev_id = int(data["id"])
            action = data["action"]
            source = (data.get("source") or "review").strip()
            days_param = int(data.get("days") or 0)
            note_param = (data.get("note") or "").strip()
            req_uid = int(data.get("telegram_user_id") or 0)
        except Exception:
            handler._send_json(400, {"ok": False, "error": "bad_request"})
            return True
        auth_uid = handler._authorize(req_uid)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        uid = auth_uid
        lead = db.get_fsbo_lead(rev_id)
        if not lead:
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        access = db.check_fsbo_territory_access(uid, lead, "district", has_unfinished_own=False)
        if access.get("read_only"):
            handler._send_json(
                403,
                {
                    "ok": False,
                    "error": "territory_protected",
                    "owner_name": access.get("territory_owner_name") or "",
                },
            )
            return True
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
        handler._send_json(200, {"ok": True})
        return True
    if path_only == "/api/territory-referral":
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
        try:
            fsbo_id = int(data.get("fsbo_id") or 0)
        except (TypeError, ValueError):
            fsbo_id = 0
        note = str(data.get("note") or "").strip()[:400]
        lead = db.get_fsbo_lead(fsbo_id) if fsbo_id > 0 else None
        if not lead:
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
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
    
        handler._send_json(
            200,
            {
                "ok": True,
                "notified_name": target_name,
                "notified_count": sent,
            },
        )
        return True
    if path_only == "/api/fsbo-check":
        data = handler._read_json_body(max_bytes=500_000)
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
        items = data.get("items") or []
        if not isinstance(items, list):
            handler._send_json(400, {"ok": False, "error": "invalid_items"})
            return True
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
        handler._send_json(200, {"ok": True, "results": db.check_fsbo_archive_status(prep_chk)})
        return True
    
    if path_only not in ("/api/fsbo-ingest", "/api/review-listings"):
        return False
    
    api_key = handler.headers.get("X-Api-Key", "").strip()
    if api_key != settings.ingest_api_key:
        handler._send_json(401, {"ok": False, "error": "unauthorized"})
        return True
    
    try:
        length = int(handler.headers.get("Content-Length", "0"))
        raw = handler.rfile.read(min(length, 1_000_000))
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        handler._send_json(400, {"ok": False, "error": "invalid_json"})
        return True
    
    uid = int(data.get("telegram_user_id") or 0)
    if uid and not (db.is_admin(uid) or uid in db.get_approved_agent_ids()):
        handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
        return True
    
    items = data.get("items") or []
    if not isinstance(items, list) or not items:
        handler._send_json(400, {"ok": False, "error": "empty_items"})
        return True
    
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
                "zoning_status": str(raw_item.get("zoning_status") or "")[:80],
                "kaks_emsal": str(raw_item.get("kaks_emsal") or "")[:40],
                "gabari": str(raw_item.get("gabari") or "")[:40],
                "deed_status": str(raw_item.get("deed_status") or "")[:60],
                "ada_no": str(raw_item.get("ada_no") or "")[:30],
                "parsel_no": str(raw_item.get("parsel_no") or "")[:30],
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
            _facade._notify_ingested(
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
    handler._send_json(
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
    return True
