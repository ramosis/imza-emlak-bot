from __future__ import annotations

import json as _json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

from config import DB_PATH, settings
from services.normalizer import (
    BUDGET_FLEXIBILITY,
    budget_ok,
    normalize_listing_type,
    normalize_neighborhood,
    normalize_property_type,
    normalize_rooms,
    parse_location_text,
    rooms_match,
    tr_norm,
)


class RequestsAgentsMixin:
    def add_client_request(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        raw_pt = str(data.get("property_type", "") or "").strip()
        norm_pt = "" if (not raw_pt or tr_norm(raw_pt) == "farketmez") else normalize_property_type(raw_pt)
        norm_lt = normalize_listing_type(str(data.get("listing_type", "") or "")) or data["listing_type"]
        min_s = max(0, int(data.get("min_sqm") or 0))
        max_s = max(0, int(data.get("max_sqm") or 0))
        if min_s > 0 and max_s > 0 and min_s > max_s:
            min_s, max_s = max_s, min_s
        s_mode = str(data.get("sqm_mode") or "net").strip().lower()
        if s_mode not in ("net", "gross"):
            s_mode = "net"
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO client_requests (
                    telegram_user_id, client_name, phone, listing_type,
                    property_type, city, district, neighborhood,
                    rooms, min_sqm, max_sqm, sqm_mode, max_price, notes, source, created_by, active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    int(data.get("telegram_user_id", 0) or 0),
                    data["client_name"],
                    data.get("phone", ""),
                    norm_lt,
                    norm_pt,
                    data.get("city", ""),
                    data.get("district", ""),
                    data.get("neighborhood", ""),
                    data.get("rooms", ""),
                    min_s,
                    max_s,
                    s_mode,
                    int(data.get("max_price", 0) or 0),
                    data.get("notes", ""),
                    data.get("source", "office"),
                    int(data.get("created_by", 0) or 0),
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM client_requests WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return dict(row)

    def get_client_request(self, req_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM client_requests WHERE id = ?", (req_id,)).fetchone()
            return dict(row) if row else None

    def close_client_request(self, req_id: int) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE client_requests SET active = 0 WHERE id = ?", (req_id,))

    @staticmethod
    def _sqm_matches_request(item: Dict[str, Any], req: Dict[str, Any]) -> bool:
        req_min = int(req.get("min_sqm") or 0)
        req_max = int(req.get("max_sqm") or 0)
        if req_min <= 0 and req_max <= 0:
            return True
        from services.market_analytics import extract_sqm_info

        req_mode = str(req.get("sqm_mode") or "net").strip().lower()
        if req_mode not in ("net", "gross", "auto"):
            req_mode = "net"
        sqm, _ = extract_sqm_info(item, sqm_mode=req_mode, pt=str(item.get("property_type") or ""))
        if sqm <= 0:
            return False
        if req_min > 0 and sqm < req_min:
            return False
        if req_max > 0 and sqm > req_max:
            return False
        return True

    def _matches(self, prop: Dict[str, Any], req: Dict[str, Any]) -> bool:
        if tr_norm(str(prop.get("listing_type") or "")) != tr_norm(str(req.get("listing_type") or "")):
            return False

        req_ptype_raw = str(req.get("property_type") or "").strip()
        if req_ptype_raw and tr_norm(req_ptype_raw) != "farketmez":
            if tr_norm(normalize_property_type(req_ptype_raw)) != tr_norm(
                normalize_property_type(str(prop.get("property_type") or ""))
            ):
                return False

        req_city = tr_norm(req.get("city") or "")
        if req_city and req_city != "farketmez":
            if req_city not in tr_norm(prop.get("city") or ""):
                return False

        req_district = tr_norm(req.get("district") or "")
        if req_district and req_district != "farketmez":
            prop_dist = tr_norm(prop.get("district") or "")
            prop_nb = tr_norm(normalize_neighborhood(prop.get("neighborhood") or ""))
            if req_district not in prop_dist and req_district not in prop_nb:
                return False

        req_nb = tr_norm(normalize_neighborhood(req.get("neighborhood") or ""))
        if req_nb and req_nb != "farketmez":
            prop_nb = tr_norm(normalize_neighborhood(prop.get("neighborhood") or ""))
            if req_nb not in prop_nb:
                return False

        if not rooms_match(prop.get("rooms") or "", req.get("rooms") or ""):
            return False

        if not self._sqm_matches_request(prop, req):
            return False

        req_max_price = int(req.get("max_price") or 0)
        prop_price = int(prop.get("price") or 0)
        if not budget_ok(prop_price, req_max_price, BUDGET_FLEXIBILITY):
            return False

        return True

    def find_matching_requests(self, prop: Dict[str, Any]) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM client_requests WHERE active = 1 AND listing_type = ? ORDER BY id DESC",
                (prop["listing_type"],),
            ).fetchall()
        return [dict(r) for r in rows if self._matches(prop, dict(r))]

    def find_matching_properties(self, req: Dict[str, Any]) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM properties WHERE status = 'aktif' AND listing_type = ? ORDER BY id DESC",
                (req["listing_type"],),
            ).fetchall()
        return [dict(r) for r in rows if self._matches(dict(r), req)]

    def list_client_requests(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM client_requests WHERE active = 1 ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def add_seller_lead(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO seller_leads (
                    telegram_user_id, name, phone, listing_type, district, details, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'yeni', ?)
                """,
                (
                    int(data.get("telegram_user_id", 0) or 0),
                    data["name"],
                    data.get("phone", ""),
                    data["listing_type"],
                    data.get("district", ""),
                    data.get("details", ""),
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM seller_leads WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return dict(row)

    def list_seller_leads(self, only_open: bool = True, limit: int = 20) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            if only_open:
                rows = conn.execute(
                    "SELECT * FROM seller_leads WHERE status != 'kapali' ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM seller_leads ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [dict(r) for r in rows]

    def get_seller_lead(self, lead_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM seller_leads WHERE id = ?", (lead_id,)).fetchone()
            return dict(row) if row else None

    def update_seller_lead_status(self, lead_id: int, status: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE seller_leads SET status = ? WHERE id = ?", (status, lead_id))

    # -------------------- DANIŞMAN YÖNETİMİ --------------------

    def get_agent(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM agents WHERE telegram_user_id = ?", (user_id,)
            ).fetchone()
            return dict(row) if row else None

    def is_admin(self, user_id: int) -> bool:
        if user_id in settings.admin_ids:
            return True
        ag = self.get_agent(user_id)
        return bool(ag and ag["role"] == "admin" and ag["status"] == "approved")

    def is_approved_agent(self, user_id: int) -> bool:
        if user_id in settings.admin_ids or user_id in settings.agent_ids:
            return True
        ag = self.get_agent(user_id)
        return bool(ag and ag["status"] == "approved")

    def upsert_agent_request(self, user_id: int, full_name: str, phone: str) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO agents (telegram_user_id, full_name, phone, role, status, created_at)
                VALUES (?, ?, ?, 'agent', 'pending', ?)
                ON CONFLICT(telegram_user_id) DO UPDATE SET
                    full_name = excluded.full_name,
                    phone = excluded.phone,
                    status = CASE WHEN agents.role = 'admin' THEN 'approved' ELSE 'pending' END
                """,
                (user_id, full_name, phone, now),
            )
            row = conn.execute(
                "SELECT * FROM agents WHERE telegram_user_id = ?", (user_id,)
            ).fetchone()
            return dict(row)

    def set_agent_status(self, user_id: int, status: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE agents SET status = ? WHERE telegram_user_id = ?", (status, user_id)
            )

    def get_agent_lang(self, user_id: int) -> str:
        if not user_id:
            return "tr"
        ag = self.get_agent(int(user_id))
        val = ((ag or {}).get("lang") or "tr").strip().lower()
        return val if val in ("tr", "de") else "tr"

    def set_agent_lang(self, user_id: int, lang: str) -> str:
        norm = "de" if (lang or "").strip().lower() == "de" else "tr"
        uid = int(user_id)
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE agents SET lang = ? WHERE telegram_user_id = ?",
                (norm, uid),
            )
            if cur.rowcount == 0:
                role = "admin" if uid in settings.admin_ids else "agent"
                status = "approved" if (uid in settings.admin_ids or uid in settings.agent_ids) else "pending"
                conn.execute(
                    "INSERT INTO agents (telegram_user_id, full_name, phone, role, status, lang, created_at) "
                    "VALUES (?, ?, '', ?, ?, ?, ?)",
                    (uid, f"Danışman {uid}", role, status, norm, now),
                )
        return norm

    @staticmethod
    def _tr_norm(text: str) -> str:
        t = (text or "").strip().lower()
        for src, dst in (
            ("ç", "c"),
            ("ğ", "g"),
            ("ı", "i"),
            ("i̇", "i"),
            ("ö", "o"),
            ("ş", "s"),
            ("ü", "u"),
        ):
            t = t.replace(src, dst)
        return t

    @classmethod
    def _matches_any_region(cls, location_text: str, regions: List[str]) -> bool:
        if not regions:
            return False
        norm_loc = cls._tr_norm(location_text)
        if not norm_loc:
            return False
        return any(cls._tr_norm(r) in norm_loc for r in regions if r.strip())

    def set_agent_regions(self, user_id: int, regions: List[str]) -> None:
        cleaned = []
        seen = set()
        for r in regions:
            val = r.strip()
            key = self._tr_norm(val)
            if val and key not in seen:
                seen.add(key)
                cleaned.append(val)
        csv = ", ".join(cleaned)
        with self.connect() as conn:
            conn.execute(
                "UPDATE agents SET assigned_regions = ? WHERE telegram_user_id = ?",
                (csv, user_id),
            )

    def get_agent_regions(self, user_id: int) -> List[str]:
        ag = self.get_agent(user_id)
        if not ag:
            return []
        raw = ag.get("assigned_regions") or ""
        return [p.strip() for p in raw.split(",") if p.strip()]

    def get_other_agents_regions(self, exclude_user_id: int) -> List[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT assigned_regions FROM agents WHERE status = 'approved' AND role != 'admin' AND telegram_user_id != ?",
                (exclude_user_id,),
            ).fetchall()
        out: List[str] = []
        for r in rows:
            raw = r["assigned_regions"] or ""
            out.extend(p.strip() for p in raw.split(",") if p.strip())
        return out

    def find_region_owner(self, location_text: str) -> Optional[int]:
        info = self.get_region_owner_info(location_text)
        return int(info["telegram_user_id"]) if info else None

    def get_region_owner_info(self, location_text: str) -> Optional[Dict[str, Any]]:
        if not location_text:
            return None
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT telegram_user_id, full_name, phone, assigned_regions FROM agents WHERE status = 'approved' AND role != 'admin' AND assigned_regions != ''"
            ).fetchall()
        for r in rows:
            regs = [p.strip() for p in (r["assigned_regions"] or "").split(",") if p.strip()]
            if self._matches_any_region(location_text, regs):
                uid = int(r["telegram_user_id"])
                return {
                    "telegram_user_id": uid,
                    "full_name": (r["full_name"] or "").strip() or f"Danışman {uid}",
                    "phone": (r["phone"] or "").strip(),
                }
        return None

    def check_fsbo_territory_access(
        self,
        user_id: int,
        item: Dict[str, Any],
        loc_field: str = "district",
        has_unfinished_own: bool = False,
    ) -> Dict[str, Any]:
        """Bir danışmanın belirli bir FSBO kaydı üzerindeki erişim durumunu döner."""
        if self.is_admin(user_id):
            return {
                "read_only": False,
                "territory_owner_id": 0,
                "territory_owner_name": "",
                "territory_reason": "",
            }
        loc = str(item.get(loc_field) or "")
        owner = self.get_region_owner_info(loc)
        if owner and int(owner["telegram_user_id"]) != int(user_id):
            return {
                "read_only": True,
                "territory_owner_id": int(owner["telegram_user_id"]),
                "territory_owner_name": owner["full_name"],
                "territory_reason": "other_agent",
            }
        assigned_to = int(item.get("assigned_to") or 0)
        if assigned_to and assigned_to != int(user_id):
            ag = self.get_agent(assigned_to)
            ag_name = (ag.get("full_name") or "").strip() if ag else ""
            return {
                "read_only": True,
                "territory_owner_id": assigned_to,
                "territory_owner_name": ag_name or f"Danışman {assigned_to}",
                "territory_reason": "assigned_other",
            }
        my_regions = self.get_agent_regions(user_id)
        if my_regions and has_unfinished_own and not self._matches_any_region(loc, my_regions):
            return {
                "read_only": True,
                "territory_owner_id": 0,
                "territory_owner_name": "",
                "territory_reason": "own_unfinished",
            }
        return {
            "read_only": False,
            "territory_owner_id": 0,
            "territory_owner_name": "",
            "territory_reason": "",
        }

    def annotate_explore_items_for_agent(
        self,
        user_id: int,
        items: List[Dict[str, Any]],
        loc_field: str = "district",
        unfinished_statuses: Optional[set[str]] = None,
    ) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """
        'Bölgeyi Koru, Bilgiyi Aç' modu:
        - Hiçbir mahalleyi gizlemez; danışman tüm Kütahya'da arama ve piyasa incelemesi yapabilir.
        - Başka danışmanın bölgesindeki veya başkasına atanmış kayıtlarda read_only=True + sorumlu adı işaretler.
        - Kendi bölgesinde bitmemiş kaydı varsa serbest bölgeleri salt-okunur işaretler.
        """
        if self.is_admin(user_id):
            out = [
                {
                    **it,
                    "read_only": False,
                    "territory_owner_id": 0,
                    "territory_owner_name": "",
                    "territory_reason": "",
                }
                for it in items
            ]
            return out, {"restricted_to_own": False, "my_regions": [], "explore_mode": True}

        unfinished = unfinished_statuses if unfinished_statuses is not None else {"yeni"}
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT telegram_user_id, full_name, role, status, assigned_regions FROM agents WHERE status = 'approved'"
            ).fetchall()

        name_by_uid: Dict[int, str] = {}
        other_region_owners: List[tuple[int, str, List[str]]] = []
        my_regions: List[str] = []
        for r in rows:
            ruid = int(r["telegram_user_id"])
            rname = (r["full_name"] or "").strip() or f"Danışman {ruid}"
            name_by_uid[ruid] = rname
            regs = [p.strip() for p in (r["assigned_regions"] or "").split(",") if p.strip()]
            if ruid == int(user_id):
                my_regions = regs
            elif r["role"] != "admin" and regs:
                other_region_owners.append((ruid, rname, regs))

        has_unfinished_own = False
        if my_regions:
            for it in items:
                if it.get("status") in unfinished and self._matches_any_region(
                    str(it.get(loc_field) or ""), my_regions
                ):
                    has_unfinished_own = True
                    break

        annotated: List[Dict[str, Any]] = []
        for it in items:
            loc = str(it.get(loc_field) or "")
            ro = False
            owner_id = 0
            owner_name = ""
            reason = ""

            for ruid, rname, regs in other_region_owners:
                if self._matches_any_region(loc, regs):
                    ro = True
                    owner_id = ruid
                    owner_name = rname
                    reason = "other_agent"
                    break

            if not ro:
                assigned_to = int(it.get("assigned_to") or 0)
                if assigned_to and assigned_to != int(user_id):
                    ro = True
                    owner_id = assigned_to
                    owner_name = name_by_uid.get(assigned_to, f"Danışman {assigned_to}")
                    reason = "assigned_other"
                elif my_regions and has_unfinished_own and not self._matches_any_region(loc, my_regions):
                    ro = True
                    reason = "own_unfinished"

            annotated.append(
                {
                    **it,
                    "read_only": ro,
                    "territory_owner_id": owner_id,
                    "territory_owner_name": owner_name,
                    "territory_reason": reason,
                }
            )

        return annotated, {"restricted_to_own": False, "my_regions": my_regions, "explore_mode": True}

    def filter_items_for_agent(
        self,
        user_id: int,
        items: List[Dict[str, Any]],
        loc_field: str,
        unfinished_statuses: set[str],
    ) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """
        Bölge izolasyonu ve öncelik kuralı:
        1. Admin her şeyi görür.
        2. Başka bir danışmana atanmış bölgedeki kayıtlar diğer danışmanlara ASLA gösterilmez.
        3. Danışmanın kendi atanmış bölgelerinde bitmemiş kaydı varsa, diğer bölgeler gizlenir.
        """
        if self.is_admin(user_id):
            return items, {"restricted_to_own": False, "my_regions": []}

        # Tek kişiye atanmış görevleri başka danışmanlardan gizle (havuzdakiler assigned_to=0 herkesçe görülebilir)
        items = [
            it for it in items
            if not it.get("assigned_to") or int(it.get("assigned_to") or 0) == user_id
        ]

        my_regions = self.get_agent_regions(user_id)
        claimed_by_others = self.get_other_agents_regions(user_id)

        allowed = [
            it for it in items
            if not self._matches_any_region(str(it.get(loc_field) or ""), claimed_by_others)
        ]

        if not my_regions:
            return allowed, {"restricted_to_own": False, "my_regions": []}

        own_items = [
            it for it in allowed
            if self._matches_any_region(str(it.get(loc_field) or ""), my_regions)
        ]
        has_unfinished_own = any(it.get("status") in unfinished_statuses for it in own_items)
        if has_unfinished_own:
            return own_items, {"restricted_to_own": True, "my_regions": my_regions}

        return allowed, {"restricted_to_own": False, "my_regions": my_regions}

    def list_agents(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM agents ORDER BY role DESC, status ASC, created_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_approved_agent_ids(self) -> List[int]:
        ids = set(settings.admin_ids) | set(settings.agent_ids)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT telegram_user_id FROM agents WHERE status = 'approved'"
            ).fetchall()
            for r in rows:
                ids.add(int(r["telegram_user_id"]))
        return sorted(ids)

