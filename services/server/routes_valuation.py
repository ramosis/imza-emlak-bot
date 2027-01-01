from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse
from typing import Any, Dict, List

from config import BASE_DIR, settings
from services.market_analytics import compute_agency_scorecard, compute_market_index, valuate_property
from services.poi_service import get_pois_payload
from services.server.common import _facade_db, _facade_media_dir


def handle_valuation_get(handler: Any, path_only: str, qs: Dict[str, List[str]]) -> bool:
    db = _facade_db()
    MEDIA_DIR = _facade_media_dir()
    if path_only == "/health":
        handler._send_json(200, {"ok": True, "service": "imza-ingest"})
    elif path_only == "/app":
        app_file = BASE_DIR / "webapp" / "index.html"
        if not app_file.exists():
            handler._send_json(404, {"ok": False, "error": "webapp_missing"})
            return True
        body = app_file.read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    elif path_only in ("/harita", "/map"):
        map_file = BASE_DIR / "webapp" / "map.html"
        if not map_file.exists():
            handler._send_json(404, {"ok": False, "error": "map_webapp_missing"})
            return True
        body = map_file.read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    elif path_only in ("/mimari", "/architecture"):
        arch_file = BASE_DIR / "webapp" / "mimari.html"
        if not arch_file.exists():
            handler._send_json(404, {"ok": False, "error": "architecture_page_missing"})
            return True
        body = arch_file.read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    elif path_only.startswith("/js/"):
        fname = path_only[4:]
        if not re.fullmatch(r"[a-z0-9_]+\.js", fname):
            handler._send_json(404, {"ok": False, "error": "not_found"})
            return True
        js_file = BASE_DIR / "webapp" / "js" / fname
        if not js_file.exists():
            handler._send_json(404, {"ok": False, "error": "js_missing"})
            return True
        body = js_file.read_bytes()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/javascript; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    elif path_only == "/harita-manifest.json":
        manifest = {
            "name": f"{settings.office_name} — Hızlı Değerleme & Harita",
            "short_name": "İmza Harita",
            "start_url": "/harita",
            "display": "standalone",
            "background_color": "#0e1116",
            "theme_color": "#0e1116",
        }
        handler._send_json(200, manifest)
        return True
    if path_only == "/api/market-index":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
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
        handler._send_json(200, {"ok": True, "lang": db.get_agent_lang(auth_uid), **res})
    elif path_only == "/api/agency-scorecard":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        lt_q = ((qs.get("listing_type") or [""])[0] or "").strip()
        pt_q = ((qs.get("property_type") or [""])[0] or "").strip()
        sqm_q = ((qs.get("sqm_mode") or ["net"])[0] or "net").strip().lower()
        sort_q = ((qs.get("sort") or ["count"])[0] or "count").strip().lower()
        q_str = ((qs.get("q") or [""])[0] or "").strip()
        try:
            days_q = int((qs.get("days") or ["0"])[0] or 0)
        except ValueError:
            days_q = 0
        try:
            min_l = int((qs.get("min_listings") or ["1"])[0] or 1)
        except ValueError:
            min_l = 1
        res = compute_agency_scorecard(
            db,
            listing_type=lt_q,
            property_type=pt_q,
            sqm_mode=sqm_q,
            days=max(0, days_q),
            q=q_str,
            sort_by=sort_q,
            min_listings=max(1, min_l),
        )
        handler._send_json(200, res)
        return True
    elif path_only == "/api/valuate":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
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
        handler._send_json(200, res)
    elif path_only == "/api/pois":
        qs = parse_qs(urlparse(handler.path).query)
        uid_q = int((qs.get("uid") or ["0"])[0] or 0)
        auth_uid = handler._authorize(uid_q)
        if auth_uid is None:
            handler._send_json(401, {"ok": False, "error": "unauthorized"})
            return True
        if auth_uid < 0:
            handler._send_json(403, {"ok": False, "error": "agent_not_approved"})
            return True
        cats_raw = ((qs.get("cats") or [""])[0] or "").strip()
        cats = [c for c in cats_raw.split(",") if c.strip()] if cats_raw else None
        handler._send_json(200, get_pois_payload(cats=cats))
        return True
    return False
