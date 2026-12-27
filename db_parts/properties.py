from __future__ import annotations

import json as _json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

from config import DB_PATH, settings
from services.hook_extractor import extract_builder_name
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


class PropertiesMixin:
    def _next_property_code(self, conn: sqlite3.Connection) -> str:
        row = conn.execute("SELECT MAX(id) AS max_id FROM properties").fetchone()
        next_num = (row["max_id"] or 0) + 1001
        return f"EML-{next_num}"

    def add_property(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        norm_nb = normalize_neighborhood(data.get("neighborhood", ""))
        norm_lt = normalize_listing_type(data.get("listing_type", "")) or data["listing_type"]
        norm_pt = normalize_property_type(data.get("property_type", "Daire"))
        norm_rooms = normalize_rooms(data.get("rooms", ""))
        gross_sqm = int(data.get("gross_sqm", 0) or 0)
        net_sqm = int(data.get("net_sqm", 0) or 0)
        area_sqm = int(data.get("area_sqm", 0) or 0) or net_sqm or gross_sqm
        builder_val = str(data.get("builder_name", "") or "").strip()[:60]
        if not builder_val:
            builder_val = extract_builder_name([data.get("title", ""), data.get("description", "")])
        with self.connect() as conn:
            code = self._next_property_code(conn)
            cur = conn.execute(
                """
                INSERT INTO properties (
                    code, listing_type, property_type, city, district, neighborhood,
                    title, rooms, area_sqm, gross_sqm, net_sqm, floor,
                    dues, building_age, heating, ada_no, parsel_no, zoning_status, builder_name,
                    price, price_updated_at, currency, features,
                    description, owner_name, owner_phone, owner_notes,
                    eids_code, portal_url, lat, lng,
                    status, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    code,
                    norm_lt,
                    norm_pt,
                    data.get("city", ""),
                    data.get("district", ""),
                    norm_nb,
                    data["title"],
                    norm_rooms,
                    area_sqm,
                    gross_sqm,
                    net_sqm,
                    data.get("floor", ""),
                    int(data.get("dues", 0) or 0),
                    str(data.get("building_age", "") or "").strip()[:30],
                    str(data.get("heating", "") or "").strip()[:40],
                    str(data.get("ada_no", "") or "").strip()[:24],
                    str(data.get("parsel_no", "") or "").strip()[:24],
                    str(data.get("zoning_status", "") or "").strip()[:50],
                    builder_val,
                    int(data.get("price", 0) or 0),
                    now,
                    data.get("currency", "TL"),
                    data.get("features", ""),
                    data.get("description", ""),
                    data.get("owner_name", ""),
                    data.get("owner_phone", ""),
                    data.get("owner_notes", ""),
                    str(data.get("eids_code", "") or "").strip(),
                    str(data.get("portal_url", "") or "").strip(),
                    float(data.get("lat", 0) or 0),
                    float(data.get("lng", 0) or 0),
                    data.get("status", "aktif"),
                    int(data.get("created_by", 0) or 0),
                    now,
                ),
            )
            prop_id = cur.lastrowid
            self._record_price_point_conn(
                conn, "property", int(prop_id), int(data.get("price", 0) or 0), now
            )
            row = conn.execute("SELECT * FROM properties WHERE id = ?", (prop_id,)).fetchone()
            return dict(row)

    def add_media(
        self,
        property_id: int,
        media_type: str,
        file_path: str,
        telegram_file_id: str = "",
        room_label: str = "",
        is_cover: int = 0,
    ) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) + 1 AS next_order FROM property_media WHERE property_id = ?",
                (property_id,),
            ).fetchone()
            sort_order = row["next_order"]
            if is_cover:
                conn.execute(
                    "UPDATE property_media SET is_cover = 0 WHERE property_id = ?",
                    (property_id,),
                )
            cur = conn.execute(
                """
                INSERT INTO property_media (
                    property_id, media_type, file_path, telegram_file_id,
                    room_label, is_cover, sort_order, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    property_id,
                    media_type,
                    file_path,
                    telegram_file_id,
                    room_label,
                    int(bool(is_cover)),
                    sort_order,
                    now,
                ),
            )
            if media_type == "photo":
                conn.execute("DELETE FROM photo_tasks WHERE property_id = ?", (property_id,))
            return int(cur.lastrowid)

    def get_media_by_ids(self, media_ids: List[int]) -> List[Dict[str, Any]]:
        if not media_ids:
            return []
        placeholders = ",".join("?" for _ in media_ids)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM property_media WHERE id IN ({placeholders})",
                media_ids,
            ).fetchall()
        by_id = {int(r["id"]): dict(r) for r in rows}
        return [by_id[mid] for mid in media_ids if mid in by_id]

    def get_media_item(self, media_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM property_media WHERE id = ?", (media_id,)
            ).fetchone()
            return dict(row) if row else None

    def delete_media(self, media_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM property_media WHERE id = ?", (media_id,))

    def set_cover_media(self, property_id: int, media_id: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE property_media SET is_cover = 0 WHERE property_id = ?",
                (property_id,),
            )
            conn.execute(
                "UPDATE property_media SET is_cover = 1 WHERE id = ? AND property_id = ?",
                (media_id, property_id),
            )

    def update_media_room(self, media_id: int, room_label: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE property_media SET room_label = ? WHERE id = ?",
                (room_label.strip(), media_id),
            )

    def update_media_archive(
        self, media_id: int, archive_chat_id: int, archive_message_id: int
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE property_media SET archive_chat_id = ?, archive_message_id = ? WHERE id = ?",
                (archive_chat_id, archive_message_id, media_id),
            )

    def update_media_customer_file_id(self, media_id: int, customer_file_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE property_media SET customer_file_id = ? WHERE id = ?",
                (customer_file_id, media_id),
            )

    def update_media_telegram_file_id(self, media_id: int, telegram_file_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE property_media SET telegram_file_id = ? WHERE id = ?",
                (telegram_file_id, media_id),
            )

    def clear_media_file_path(self, media_id: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE property_media SET file_path = '' WHERE id = ?",
                (media_id,),
            )

    def add_processed_media(
        self,
        property_id: int,
        content_type: str,
        file_path: str = "",
        archive_chat_id: int = 0,
        archive_message_id: int = 0,
    ) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO processed_media (
                    property_id, content_type, file_path,
                    archive_chat_id, archive_message_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (property_id, content_type, file_path, archive_chat_id, archive_message_id, now),
            )
            return int(cur.lastrowid)

    def get_processed_media(self, property_id: int) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM processed_media WHERE property_id = ? ORDER BY id DESC",
                (property_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_property_field(self, property_id: int, field: str, value: Any) -> None:
        allowed = {
            "listing_type",
            "property_type",
            "city",
            "district",
            "neighborhood",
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
            "price",
            "title",
            "description",
            "features",
            "owner_name",
            "owner_phone",
            "owner_notes",
            "status",
            "eids_code",
            "portal_url",
            "lat",
            "lng",
        }
        if field not in allowed:
            raise ValueError(f"İzin verilmeyen alan: {field}")
        if field == "neighborhood":
            value = normalize_neighborhood(str(value or ""))
        elif field == "rooms":
            value = normalize_rooms(str(value or ""))
        elif field == "property_type":
            value = normalize_property_type(str(value or "Daire"))
        elif field == "listing_type":
            value = normalize_listing_type(str(value or "")) or str(value or "satilik")
        with self.connect() as conn:
            if field == "price":
                now = datetime.now().isoformat(timespec="seconds")
                new_p = int(value or 0)
                old_row = conn.execute(
                    "SELECT price, price_updated_at, created_at FROM properties WHERE id = ?",
                    (property_id,),
                ).fetchone()
                if old_row and int(old_row["price"] or 0) > 0 and int(old_row["price"] or 0) != new_p:
                    old_ts = str(old_row["price_updated_at"] or old_row["created_at"] or now)
                    self._record_price_point_conn(conn, "property", property_id, int(old_row["price"]), old_ts)
                conn.execute(
                    "UPDATE properties SET price = ?, price_updated_at = ? WHERE id = ?",
                    (new_p, now, property_id),
                )
                if new_p > 0:
                    self._record_price_point_conn(conn, "property", property_id, new_p, now)
            else:
                conn.execute(f"UPDATE properties SET {field} = ? WHERE id = ?", (value, property_id))

    def update_property_fields(self, property_id: int, patch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        for k, v in patch.items():
            self.update_property_field(property_id, k, v)
        return self.get_property(property_id)

    def update_property_location(self, property_id: int, lat: float, lng: float) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE properties SET lat = ?, lng = ? WHERE id = ?",
                (float(lat), float(lng), property_id),
            )

    def get_property(self, property_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM properties WHERE id = ?", (property_id,)).fetchone()
            return dict(row) if row else None

    def get_property_by_code(self, code: str) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM properties WHERE UPPER(code) = UPPER(?)", (code.strip(),)
            ).fetchone()
            return dict(row) if row else None

    def get_property_media(self, property_id: int) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM property_media WHERE property_id = ? ORDER BY is_cover DESC, sort_order ASC, id ASC",
                (property_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_media_by_id(self, media_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM property_media WHERE id = ?", (int(media_id),)).fetchone()
            return dict(row) if row else None

    def delete_property(self, property_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM properties WHERE id = ?", (property_id,)).fetchone()
            if not row:
                return None
            prop = dict(row)
            conn.execute("DELETE FROM properties WHERE id = ?", (property_id,))
            conn.execute(
                "UPDATE delete_requests SET status = 'approved' WHERE property_id = ? AND status = 'pending'",
                (property_id,),
            )
            return prop

    def add_delete_request(
        self,
        property_id: int,
        property_code: str,
        property_title: str,
        requested_by: int,
        reason: str = "",
    ) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO delete_requests (
                    property_id, property_code, property_title, requested_by, reason, status, created_at
                ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
                """,
                (property_id, property_code, property_title, requested_by, reason, now),
            )
            row = conn.execute("SELECT * FROM delete_requests WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def get_delete_request(self, req_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM delete_requests WHERE id = ?", (req_id,)).fetchone()
            return dict(row) if row else None

    def resolve_delete_request(self, req_id: int, status: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE delete_requests SET status = ? WHERE id = ?", (status, req_id))

    def list_pending_delete_requests(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM delete_requests WHERE status = 'pending' ORDER BY id DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def list_properties(
        self,
        status: Optional[str] = "aktif",
        listing_type: Optional[str] = None,
        query: Optional[str] = None,
        max_price: Optional[int] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []

        if status:
            clauses.append("status = ?")
            params.append(status)
        if listing_type:
            clauses.append("listing_type = ?")
            params.append(listing_type)
        if max_price and max_price > 0:
            clauses.append("price <= ?")
            params.append(max_price)
        if query:
            like = f"%{query.strip()}%"
            clauses.append(
                "(code LIKE ? OR title LIKE ? OR district LIKE ? OR neighborhood LIKE ? OR rooms LIKE ? OR features LIKE ?)"
            )
            params.extend([like, like, like, like, like, like])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit_sql = " LIMIT ?" if limit and limit > 0 else ""
        sql = f"SELECT * FROM properties {where_sql} ORDER BY id DESC{limit_sql}"
        if limit_sql:
            params.append(limit)

        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def update_property_status(self, property_id: int, status: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE properties SET status = ? WHERE id = ?", (status, property_id))
            if status in ("pasif", "satildi"):
                conn.execute("DELETE FROM photo_tasks WHERE property_id = ?", (property_id,))

    def ensure_photo_task(
        self, property_id: int, property_code: str, property_title: str, assigned_to: int
    ) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO photo_tasks (property_id, property_code, property_title, assigned_to, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (property_id, property_code, property_title, int(assigned_to), now),
            )

    def delete_photo_task_for_property(self, property_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM photo_tasks WHERE property_id = ?", (property_id,))

    def list_photo_tasks(self, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            if user_id and not self.is_admin(user_id):
                rows = conn.execute(
                    """
                    SELECT pt.* FROM photo_tasks pt
                    JOIN properties p ON p.id = pt.property_id
                    WHERE p.status NOT IN ('pasif', 'satildi') AND pt.assigned_to = ?
                    ORDER BY pt.id DESC
                    """,
                    (int(user_id),),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT pt.* FROM photo_tasks pt
                    JOIN properties p ON p.id = pt.property_id
                    WHERE p.status NOT IN ('pasif', 'satildi')
                    ORDER BY pt.id DESC
                    """
                ).fetchall()
            return [dict(r) for r in rows]

