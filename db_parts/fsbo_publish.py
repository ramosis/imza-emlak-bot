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
    clean_listing_photo_urls,
    normalize_listing_type,
    normalize_neighborhood,
    normalize_property_type,
    normalize_rooms,
    parse_location_text,
    rooms_match,
    tr_norm,
)


class FsboPublishMixin:
    # -------------------- FSBO & TAKİP CRM --------------------

    def add_fsbo_lead(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        loc_parsed = parse_location_text(str(data.get("district") or ""))
        nb_std = normalize_neighborhood(data.get("neighborhood_std") or data.get("neighborhood") or loc_parsed.get("neighborhood") or "")
        title_str = str(data.get("title") or "").strip()
        specs_str = str(data.get("specs_text") or "").strip()
        listing_url = str(data.get("listing_url") or "").strip()
        raw_ptype = str(data.get("property_type") or "").strip()
        inferred_ptype = (
            raw_ptype
            if raw_ptype and raw_ptype != "Daire"
            else normalize_property_type(
                f"{raw_ptype} {title_str} {data.get('owner_name', '')} {listing_url} {specs_str} {data.get('notes', '')}"
            )
        )
        clean_urls = clean_listing_photo_urls(
            data.get("photo_urls_json") or data.get("photo_urls") or [],
            str(data.get("photo_url") or ""),
        )
        cover = clean_urls[0] if clean_urls else ""

        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO fsbo_leads (
                    created_by, assigned_to, title, owner_name, phone, district, neighborhood, neighborhood_std,
                    property_type, price, gross_sqm, net_sqm, listing_url, portal, listing_date,
                    sahibinden_city_id, sahibinden_town_id, sahibinden_neighborhood_id,
                    photo_url, photo_urls_json, external_id, specs_text, advertiser_name, seller_type,
                    next_call_at, status, notes, reminded, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    int(data.get("created_by", 0) or 0),
                    int(data.get("assigned_to", data.get("created_by", 0)) or 0),
                    title_str,
                    data["owner_name"],
                    data.get("phone", ""),
                    data.get("district", ""),
                    nb_std,
                    nb_std,
                    inferred_ptype,
                    int(data.get("price", 0) or 0),
                    int(data.get("gross_sqm", 0) or 0),
                    int(data.get("net_sqm", 0) or 0),
                    listing_url,
                    str(data.get("portal") or "sahibinden").strip(),
                    str(data.get("listing_date") or "").strip(),
                    int(data.get("sahibinden_city_id") or 0),
                    int(data.get("sahibinden_town_id") or 0),
                    int(data.get("sahibinden_neighborhood_id") or 0),
                    cover,
                    _json.dumps(clean_urls, ensure_ascii=False),
                    str(data.get("external_id") or "").strip(),
                    specs_str,
                    str(data.get("advertiser_name") or "").strip(),
                    str(data.get("seller_type") or "").strip(),
                    data.get("next_call_at", ""),
                    data.get("status", "yeni"),
                    data.get("notes", ""),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM fsbo_leads WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def list_fsbo_leads(
        self,
        only_due: bool = False,
        status: Optional[str] = None,
        exclude_agency: bool = True,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        now = datetime.now().isoformat(timespec="seconds")
        limit_sql = " LIMIT ?" if limit and limit > 0 else ""
        params: List[Any] = []
        if only_due:
            sql = (
                "SELECT * FROM fsbo_leads "
                "WHERE status NOT IN ('portfoye_donustu', 'emlak_ofisi', 'olumsuz', 'yayinda_degil') "
                "  AND next_call_at != '' "
                "  AND next_call_at <= ? "
                "ORDER BY next_call_at ASC"
            )
            params.append(now)
        elif status:
            sql = "SELECT * FROM fsbo_leads WHERE status = ? ORDER BY id DESC"
            params.append(status)
        elif exclude_agency:
            sql = "SELECT * FROM fsbo_leads WHERE status NOT IN ('emlak_ofisi', 'yayinda_degil') ORDER BY id DESC"
        else:
            sql = "SELECT * FROM fsbo_leads ORDER BY id DESC"
        if limit_sql:
            sql += limit_sql
            params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def list_fsbo_leads_by_statuses(
        self, statuses: List[str], limit: int = 200, order_by_call: bool = False
    ) -> List[Dict[str, Any]]:
        if not statuses:
            return []
        placeholders = ",".join("?" for _ in statuses)
        order_sql = "CASE WHEN next_call_at = '' THEN '9999' ELSE next_call_at END ASC, id DESC" if order_by_call else "id DESC"
        limit_sql = " LIMIT ?" if limit and limit > 0 else ""
        params: List[Any] = [*statuses]
        if limit_sql:
            params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM fsbo_leads WHERE status IN ({placeholders}) ORDER BY {order_sql}{limit_sql}",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def get_fsbo_lead(self, fsbo_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM fsbo_leads WHERE id = ?", (fsbo_id,)).fetchone()
            return dict(row) if row else None

    def update_fsbo_status(self, fsbo_id: int, status: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE fsbo_leads SET status = ? WHERE id = ?", (status, fsbo_id))

    def set_fsbo_reminder(self, fsbo_id: int, next_call_at: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE fsbo_leads SET next_call_at = ?, reminded = 0 WHERE id = ?",
                (next_call_at, fsbo_id),
            )

    def get_due_fsbo_reminders(self) -> List[Dict[str, Any]]:
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM fsbo_leads
                WHERE reminded = 0
                  AND status != 'portfoye_donustu'
                  AND next_call_at != ''
                  AND next_call_at <= ?
                ORDER BY next_call_at ASC
                """,
                (now,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_fsbo_reminded(self, fsbo_id: int) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE fsbo_leads SET reminded = 1 WHERE id = ?", (fsbo_id,))

    def assign_fsbo_lead(self, fsbo_id: int, agent_id: int) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE fsbo_leads SET assigned_to = ? WHERE id = ?", (int(agent_id), fsbo_id))
        self.log_fsbo_activity(fsbo_id, int(agent_id), "assign", "")

    def update_fsbo_lead_action(
        self,
        fsbo_id: int,
        status: str,
        next_call_at: str,
        note: str = "",
        assigned_to: Optional[int] = None,
    ) -> None:
        with self.connect() as conn:
            if assigned_to is not None and note:
                conn.execute(
                    "UPDATE fsbo_leads SET status = ?, next_call_at = ?, reminded = 0, assigned_to = ?, notes = TRIM(COALESCE(notes,'') || '\n' || ?) WHERE id = ?",
                    (status, next_call_at, int(assigned_to), note, fsbo_id),
                )
            elif assigned_to is not None:
                conn.execute(
                    "UPDATE fsbo_leads SET status = ?, next_call_at = ?, reminded = 0, assigned_to = ? WHERE id = ?",
                    (status, next_call_at, int(assigned_to), fsbo_id),
                )
            elif note:
                conn.execute(
                    "UPDATE fsbo_leads SET status = ?, next_call_at = ?, reminded = 0, notes = TRIM(COALESCE(notes,'') || '\n' || ?) WHERE id = ?",
                    (status, next_call_at, note, fsbo_id),
                )
            else:
                conn.execute(
                    "UPDATE fsbo_leads SET status = ?, next_call_at = ?, reminded = 0 WHERE id = ?",
                    (status, next_call_at, fsbo_id),
                )
            row = conn.execute(
                "SELECT assigned_to, phone, advertiser_name, owner_name FROM fsbo_leads WHERE id = ?",
                (fsbo_id,),
            ).fetchone()
            act_uid = int(assigned_to if assigned_to is not None else (row["assigned_to"] if row else 0))
            if row and str(row["phone"] or "").strip() and hasattr(self, "_upsert_contact_conn"):
                from db_parts.contacts import normalize_phone_key

                lead_phone = str(row["phone"] or "").strip()
                lead_name = str(row["advertiser_name"] or row["owner_name"] or "").strip()
                if status == "emlak_ofisi":
                    self._upsert_contact_conn(conn, lead_phone, full_name=lead_name, role_tag="agency")
                elif status == "yeni":
                    pkey = normalize_phone_key(lead_phone)
                    if pkey:
                        other_ag = False
                        for fr in conn.execute(
                            "SELECT phone FROM fsbo_leads WHERE id != ? AND status = 'emlak_ofisi' AND COALESCE(phone, '') != ''",
                            (fsbo_id,),
                        ).fetchall():
                            if normalize_phone_key(fr["phone"] or "") == pkey:
                                other_ag = True
                                break
                        if not other_ag:
                            conn.execute(
                                "UPDATE contacts SET role_tag = 'fsbo' WHERE phone_norm = ? AND role_tag = 'agency'",
                                (pkey,),
                            )
        self.log_fsbo_activity(fsbo_id, act_uid, "status", status)

    def match_fsbo_with_requests(
        self,
        item: Dict[str, Any],
        flex_ratio: float = BUDGET_FLEXIBILITY,
        requests_pool: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """FSBO ilanını açık müşteri talepleriyle (+%15 fiyat esnekliği ile) karşılaştırır."""
        blob = f"{item.get('title', '')} {item.get('url', '')} {item.get('listing_url', '')} {item.get('specs_text', '')}"
        item_price = int(item.get("price") or 0)
        item_type = normalize_listing_type(blob, item_price)
        loc_text = str(item.get("location_text") or item.get("district") or "")
        item_loc = tr_norm(loc_text)
        item_nb = tr_norm(normalize_neighborhood(item.get("neighborhood_std") or parse_location_text(loc_text).get("neighborhood") or ""))
        item_ptype = tr_norm(normalize_property_type(blob))
        item_rooms = item.get("specs_text") or item.get("title") or ""

        matches: List[Dict[str, Any]] = []
        pool = requests_pool if requests_pool is not None else self.list_client_requests(limit=80)
        for req in pool:
            req_type = tr_norm(str(req.get("listing_type") or ""))
            if item_type and req_type and item_type != req_type:
                continue
            req_ptype = tr_norm(str(req.get("property_type") or ""))
            if req_ptype and req_ptype != "farketmez" and item_ptype and req_ptype != item_ptype:
                continue
            req_max = int(req.get("max_price") or 0)
            if not budget_ok(item_price, req_max, flex_ratio):
                continue
            req_nb = tr_norm(normalize_neighborhood(str(req.get("neighborhood") or "")))
            if req_nb and req_nb != "farketmez" and item_nb and req_nb not in item_nb and req_nb not in item_loc:
                continue
            req_dist = tr_norm(str(req.get("district") or ""))
            if req_dist and item_loc:
                tokens = [t.strip() for t in re.split(r"[/,\s]+", req_dist) if len(t.strip()) >= 3]
                if tokens and not any(t in item_loc or (item_nb and t in item_nb) for t in tokens):
                    continue
            if req.get("rooms") and not rooms_match(item_rooms, req.get("rooms") or ""):
                continue
            if hasattr(self, "_sqm_matches_request") and not self._sqm_matches_request(item, req):
                continue
            matches.append(
                {
                    "id": req["id"],
                    "client_name": req.get("client_name") or "Müşteri",
                    "max_price": req_max,
                    "district": req.get("district") or "",
                    "rooms": req.get("rooms") or "",
                    "min_sqm": int(req.get("min_sqm") or 0),
                    "max_sqm": int(req.get("max_sqm") or 0),
                    "sqm_mode": str(req.get("sqm_mode") or "net"),
                }
            )
        return matches

    # -------------------- YAYIN KUYRUĞU (SOSYAL MEDYA & WHATSAPP) --------------------

    def enqueue_publish(self, property_id: int, platforms: List[str]) -> List[Dict[str, Any]]:
        now = datetime.now().isoformat(timespec="seconds")
        created: List[Dict[str, Any]] = []
        with self.connect() as conn:
            for plat in platforms:
                plat_clean = tr_norm(plat)
                if plat_clean not in ("instagram", "facebook", "tiktok", "whatsapp"):
                    continue
                cur = conn.execute(
                    """
                    INSERT INTO publish_queue (property_id, platform, status, created_at)
                    VALUES (?, ?, 'pending', ?)
                    """,
                    (int(property_id), plat_clean, now),
                )
                row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (cur.lastrowid,)).fetchone()
                created.append(dict(row))
        return created

    def list_pending_publishes(self, limit: int = 10) -> List[Dict[str, Any]]:
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM publish_queue
                WHERE status = 'pending'
                  AND (next_attempt_at IS NULL OR next_attempt_at = '' OR next_attempt_at <= ?)
                ORDER BY id ASC LIMIT ?
                """,
                (now, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_publish_result(
        self, queue_id: int, status: str, external_post_id: str = "", error_msg: str = ""
    ) -> None:
        now_dt = datetime.now()
        now = now_dt.isoformat(timespec="seconds")
        with self.connect() as conn:
            if status == "failed":
                row = conn.execute(
                    "SELECT attempts FROM publish_queue WHERE id = ?", (int(queue_id),)
                ).fetchone()
                next_attempts = int((row["attempts"] if row else 0) or 0) + 1
                if next_attempts < 3:
                    next_at = (now_dt + timedelta(minutes=5 * next_attempts)).isoformat(timespec="seconds")
                    conn.execute(
                        """
                        UPDATE publish_queue
                        SET status = 'pending', attempts = ?, next_attempt_at = ?, error_msg = ?
                        WHERE id = ?
                        """,
                        (next_attempts, next_at, error_msg[:500], int(queue_id)),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE publish_queue
                        SET status = 'failed', attempts = ?, next_attempt_at = '', error_msg = ?
                        WHERE id = ?
                        """,
                        (next_attempts, error_msg[:500], int(queue_id)),
                    )
                return
            conn.execute(
                """
                UPDATE publish_queue
                SET status = ?, external_post_id = ?, error_msg = '', next_attempt_at = '', sent_at = ?
                WHERE id = ?
                """,
                (status, external_post_id[:200], now if status == "sent" else "", int(queue_id)),
            )

    def get_publish_stats(self) -> Dict[str, Any]:
        today_prefix = datetime.now().strftime("%Y-%m-%d") + "%"
        cutoff_24h = (datetime.now() - timedelta(hours=24)).isoformat(timespec="seconds")
        platforms = ("instagram", "facebook", "tiktok", "whatsapp")
        by_platform: Dict[str, Dict[str, int]] = {
            p: {"pending": 0, "sent_today": 0, "failed_24h": 0} for p in platforms
        }
        with self.connect() as conn:
            pending = conn.execute(
                "SELECT COUNT(*) FROM publish_queue WHERE status = 'pending'"
            ).fetchone()[0]
            sent_today = conn.execute(
                "SELECT COUNT(*) FROM publish_queue WHERE status = 'sent' AND sent_at LIKE ?",
                (today_prefix,),
            ).fetchone()[0]
            failed_24h = conn.execute(
                "SELECT COUNT(*) FROM publish_queue WHERE status = 'failed' AND created_at >= ?",
                (cutoff_24h,),
            ).fetchone()[0]
            wa_today = conn.execute(
                "SELECT COUNT(*) FROM publish_queue WHERE platform = 'whatsapp' AND status = 'sent' AND sent_at LIKE ?",
                (today_prefix,),
            ).fetchone()[0]
            for plat in platforms:
                p_pend = conn.execute(
                    "SELECT COUNT(*) FROM publish_queue WHERE platform = ? AND status = 'pending'",
                    (plat,),
                ).fetchone()[0]
                p_sent = conn.execute(
                    "SELECT COUNT(*) FROM publish_queue WHERE platform = ? AND status = 'sent' AND sent_at LIKE ?",
                    (plat, today_prefix),
                ).fetchone()[0]
                p_fail = conn.execute(
                    "SELECT COUNT(*) FROM publish_queue WHERE platform = ? AND status = 'failed' AND created_at >= ?",
                    (plat, cutoff_24h),
                ).fetchone()[0]
                by_platform[plat] = {
                    "pending": int(p_pend),
                    "sent_today": int(p_sent),
                    "failed_24h": int(p_fail),
                }
        return {
            "pending": int(pending),
            "sent_today": int(sent_today),
            "failed_last_24h": int(failed_24h),
            "whatsapp_today": int(wa_today),
            "whatsapp_remaining": max(0, 50 - int(wa_today)),
            "by_platform": by_platform,
        }

    def count_whatsapp_sent_today(self) -> int:
        today_prefix = datetime.now().strftime("%Y-%m-%d") + "%"
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM publish_queue WHERE platform = 'whatsapp' AND status = 'sent' AND sent_at LIKE ?",
                (today_prefix,),
            ).fetchone()
            return int(row[0] if row else 0)

    def list_property_publish_history(self, property_id: int) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM publish_queue WHERE property_id = ? ORDER BY id DESC LIMIT 20",
                (int(property_id),),
            ).fetchall()
            return [dict(r) for r in rows]

    def release_neglected_fsbo_leads(self, overdue_cutoff_iso: str) -> List[Dict[str, Any]]:
        """48 saatten fazla gecikmiş, işlem yapılmamış atanmış FSBO görevlerini ortak havuza düşürür."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM fsbo_leads
                WHERE assigned_to > 0
                  AND status NOT IN ('portfoye_donustu', 'olumsuz', 'emlak_ofisi', 'gorusuldu', 'yayinda_degil')
                  AND next_call_at != ''
                  AND next_call_at <= ?
                """,
                (overdue_cutoff_iso,),
            ).fetchall()
            released = [dict(r) for r in rows]
            if released:
                ids = [r["id"] for r in released]
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE fsbo_leads SET assigned_to = 0, reminded = 0 WHERE id IN ({placeholders})",
                    ids,
                )
            return released

