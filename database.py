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


class Database:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.init_db()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS properties (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT UNIQUE NOT NULL,
                    listing_type TEXT NOT NULL,          -- satilik | kiralik
                    property_type TEXT NOT NULL,         -- Daire | Villa | Arsa | İşyeri
                    city TEXT NOT NULL,
                    district TEXT NOT NULL,
                    neighborhood TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    rooms TEXT DEFAULT '',
                    area_sqm INTEGER DEFAULT 0,
                    floor TEXT DEFAULT '',
                    price INTEGER NOT NULL,
                    currency TEXT DEFAULT 'TL',
                    features TEXT DEFAULT '',
                    description TEXT DEFAULT '',
                    owner_name TEXT DEFAULT '',
                    owner_phone TEXT DEFAULT '',
                    owner_notes TEXT DEFAULT '',
                    eids_code TEXT DEFAULT '',
                    portal_url TEXT DEFAULT '',
                    lat REAL DEFAULT 0,
                    lng REAL DEFAULT 0,
                    status TEXT DEFAULT 'aktif',         -- aktif | opsiyonlu | satildi | pasif
                    created_by INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS property_media (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    property_id INTEGER NOT NULL,
                    media_type TEXT NOT NULL,            -- photo | video
                    file_path TEXT NOT NULL,
                    telegram_file_id TEXT DEFAULT '',
                    customer_file_id TEXT DEFAULT '',
                    room_label TEXT DEFAULT '',
                    is_cover INTEGER DEFAULT 0,
                    sort_order INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS client_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_user_id INTEGER DEFAULT 0,
                    client_name TEXT NOT NULL,
                    phone TEXT DEFAULT '',
                    listing_type TEXT NOT NULL,          -- satilik | kiralik
                    district TEXT DEFAULT '',
                    rooms TEXT DEFAULT '',
                    max_price INTEGER DEFAULT 0,
                    notes TEXT DEFAULT '',
                    source TEXT DEFAULT 'office',        -- office | customer_bot
                    active INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS seller_leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_user_id INTEGER DEFAULT 0,
                    name TEXT NOT NULL,
                    phone TEXT DEFAULT '',
                    listing_type TEXT NOT NULL,
                    district TEXT DEFAULT '',
                    details TEXT DEFAULT '',
                    status TEXT DEFAULT 'yeni',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS processed_media (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    property_id INTEGER NOT NULL,
                    content_type TEXT NOT NULL,          -- story | post | reels
                    file_path TEXT DEFAULT '',
                    archive_chat_id INTEGER DEFAULT 0,
                    archive_message_id INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS agents (
                    telegram_user_id INTEGER PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    phone TEXT DEFAULT '',
                    role TEXT DEFAULT 'agent',           -- admin | agent
                    status TEXT DEFAULT 'pending',       -- pending | approved | revoked
                    assigned_regions TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS fsbo_leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_by INTEGER DEFAULT 0,
                    assigned_to INTEGER DEFAULT 0,
                    owner_name TEXT NOT NULL,
                    phone TEXT DEFAULT '',
                    district TEXT DEFAULT '',
                    property_type TEXT DEFAULT 'Daire',
                    price INTEGER DEFAULT 0,
                    listing_url TEXT DEFAULT '',
                    photo_url TEXT DEFAULT '',
                    next_call_at TEXT DEFAULT '',
                    status TEXT DEFAULT 'yeni',          -- yeni | ulasilamadi | tekrar_ara | olumsuz | eski_musteri | randevu | portfoye_donustu
                    notes TEXT DEFAULT '',
                    reminded INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS delete_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    property_id INTEGER NOT NULL,
                    property_code TEXT NOT NULL,
                    property_title TEXT NOT NULL,
                    requested_by INTEGER NOT NULL,
                    reason TEXT DEFAULT '',
                    status TEXT DEFAULT 'pending',       -- pending | approved | passived | rejected
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS review_listings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT UNIQUE NOT NULL,
                    portal TEXT DEFAULT 'sahibinden',
                    external_id TEXT DEFAULT '',
                    title TEXT NOT NULL,
                    price INTEGER DEFAULT 0,
                    location_text TEXT DEFAULT '',
                    listing_date TEXT DEFAULT '',
                    specs_text TEXT DEFAULT '',
                    photo_url TEXT DEFAULT '',
                    photo_urls_json TEXT DEFAULT '[]',
                    advertiser_name TEXT DEFAULT '',
                    advertiser_phone TEXT DEFAULT '',
                    seller_type TEXT DEFAULT '',
                    status TEXT DEFAULT 'yeni',          -- yeni | inceleniyor | arandi | uygun_degil | fsbo_aktarildi | portfoy_oldu
                    assigned_to INTEGER DEFAULT 0,
                    added_by INTEGER DEFAULT 0,
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS photo_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    property_id INTEGER UNIQUE NOT NULL,
                    property_code TEXT NOT NULL,
                    property_title TEXT NOT NULL,
                    assigned_to INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS publish_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    property_id INTEGER NOT NULL,
                    platform TEXT NOT NULL,            -- instagram | facebook | tiktok | whatsapp
                    status TEXT DEFAULT 'pending',     -- pending | sent | failed
                    attempts INTEGER DEFAULT 0,
                    next_attempt_at TEXT DEFAULT '',
                    external_post_id TEXT DEFAULT '',
                    error_msg TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    sent_at TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS location_id_map (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    city TEXT NOT NULL,
                    district TEXT DEFAULT '',
                    neighborhood TEXT DEFAULT '',
                    sahibinden_city_id INTEGER DEFAULT 0,
                    sahibinden_town_id INTEGER DEFAULT 0,
                    sahibinden_neighborhood_id INTEGER DEFAULT 0,
                    hepsiemlak_id TEXT DEFAULT '',
                    emlakjet_id TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(city, district, neighborhood)
                );
                """
            )
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(property_media)").fetchall()
            }
            if "room_label" not in existing_cols:
                conn.execute("ALTER TABLE property_media ADD COLUMN room_label TEXT DEFAULT ''")
            if "is_cover" not in existing_cols:
                conn.execute("ALTER TABLE property_media ADD COLUMN is_cover INTEGER DEFAULT 0")
            if "archive_chat_id" not in existing_cols:
                conn.execute("ALTER TABLE property_media ADD COLUMN archive_chat_id INTEGER DEFAULT 0")
            if "archive_message_id" not in existing_cols:
                conn.execute("ALTER TABLE property_media ADD COLUMN archive_message_id INTEGER DEFAULT 0")
            if "customer_file_id" not in existing_cols:
                conn.execute("ALTER TABLE property_media ADD COLUMN customer_file_id TEXT DEFAULT ''")

            prop_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(properties)").fetchall()
            }
            if "eids_code" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN eids_code TEXT DEFAULT ''")
            if "portal_url" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN portal_url TEXT DEFAULT ''")
            if "lat" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN lat REAL DEFAULT 0")
            if "lng" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN lng REAL DEFAULT 0")
            if "gross_sqm" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN gross_sqm INTEGER DEFAULT 0")
            if "net_sqm" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN net_sqm INTEGER DEFAULT 0")

            req_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(client_requests)").fetchall()
            }
            if "property_type" not in req_cols:
                conn.execute("ALTER TABLE client_requests ADD COLUMN property_type TEXT DEFAULT ''")
            if "city" not in req_cols:
                conn.execute("ALTER TABLE client_requests ADD COLUMN city TEXT DEFAULT ''")
            if "neighborhood" not in req_cols:
                conn.execute("ALTER TABLE client_requests ADD COLUMN neighborhood TEXT DEFAULT ''")
            if "created_by" not in req_cols:
                conn.execute("ALTER TABLE client_requests ADD COLUMN created_by INTEGER DEFAULT 0")

            rev_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(review_listings)").fetchall()
            }
            if "advertiser_name" not in rev_cols:
                conn.execute("ALTER TABLE review_listings ADD COLUMN advertiser_name TEXT DEFAULT ''")
            if "advertiser_phone" not in rev_cols:
                conn.execute("ALTER TABLE review_listings ADD COLUMN advertiser_phone TEXT DEFAULT ''")
            if "seller_type" not in rev_cols:
                conn.execute("ALTER TABLE review_listings ADD COLUMN seller_type TEXT DEFAULT ''")

            agent_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(agents)").fetchall()
            }
            if "assigned_regions" not in agent_cols:
                conn.execute("ALTER TABLE agents ADD COLUMN assigned_regions TEXT DEFAULT ''")

            fsbo_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(fsbo_leads)").fetchall()
            }
            if "photo_url" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN photo_url TEXT DEFAULT ''")
            if "assigned_to" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN assigned_to INTEGER DEFAULT 0")
            if "neighborhood_std" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN neighborhood_std TEXT DEFAULT ''")
            if "neighborhood" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN neighborhood TEXT DEFAULT ''")
            if "external_id" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN external_id TEXT DEFAULT ''")
            if "photo_urls_json" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN photo_urls_json TEXT DEFAULT '[]'")
            if "specs_text" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN specs_text TEXT DEFAULT ''")
            if "advertiser_name" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN advertiser_name TEXT DEFAULT ''")
            if "seller_type" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN seller_type TEXT DEFAULT ''")
            if "gross_sqm" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN gross_sqm INTEGER DEFAULT 0")
            if "net_sqm" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN net_sqm INTEGER DEFAULT 0")
            try:
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_fsbo_external_id ON fsbo_leads(external_id)"
                )
            except Exception:
                pass

            pub_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(publish_queue)").fetchall()
            }
            if "attempts" not in pub_cols:
                conn.execute("ALTER TABLE publish_queue ADD COLUMN attempts INTEGER DEFAULT 0")
            if "next_attempt_at" not in pub_cols:
                conn.execute("ALTER TABLE publish_queue ADD COLUMN next_attempt_at TEXT DEFAULT ''")

            if "photo_url" not in rev_cols:
                conn.execute("ALTER TABLE review_listings ADD COLUMN photo_url TEXT DEFAULT ''")
            if "photo_urls_json" not in rev_cols:
                conn.execute("ALTER TABLE review_listings ADD COLUMN photo_urls_json TEXT DEFAULT '[]'")
            if "sahibinden_city_id" not in rev_cols:
                conn.execute("ALTER TABLE review_listings ADD COLUMN sahibinden_city_id INTEGER DEFAULT 0")
            if "sahibinden_town_id" not in rev_cols:
                conn.execute("ALTER TABLE review_listings ADD COLUMN sahibinden_town_id INTEGER DEFAULT 0")
            if "sahibinden_neighborhood_id" not in rev_cols:
                conn.execute("ALTER TABLE review_listings ADD COLUMN sahibinden_neighborhood_id INTEGER DEFAULT 0")
            if "gross_sqm" not in rev_cols:
                conn.execute("ALTER TABLE review_listings ADD COLUMN gross_sqm INTEGER DEFAULT 0")
            if "net_sqm" not in rev_cols:
                conn.execute("ALTER TABLE review_listings ADD COLUMN net_sqm INTEGER DEFAULT 0")

            conn.execute(
                """
                INSERT OR IGNORE INTO location_id_map (
                    city, district, neighborhood, sahibinden_city_id, created_at
                ) VALUES ('Kütahya', '', '', 43, ?)
                """,
                (datetime.now().isoformat(timespec="seconds"),),
            )

            # Admin ID'lerini otomatik onaylı admin olarak kaydet
            now = datetime.now().isoformat(timespec="seconds")
            for admin_id in settings.admin_ids:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO agents (telegram_user_id, full_name, phone, role, status, created_at)
                    VALUES (?, 'Yönetici', '', 'admin', 'approved', ?)
                    """,
                    (admin_id, now),
                )
                conn.execute(
                    "UPDATE agents SET role = 'admin', status = 'approved' WHERE telegram_user_id = ?",
                    (admin_id,),
                )
            self._cleanup_own_office_prefixes_conn(conn)

    @staticmethod
    def _clean_advertiser_name(raw_name: str, seller_type: str = "") -> str:
        name = re.sub(r"\s+", " ", (raw_name or "").strip())
        if not name:
            return ""
        stype_norm = tr_norm(seller_type)
        if stype_norm and "sahibinden" not in stype_norm:
            return name
        own_norm = tr_norm(settings.office_name or "")
        parts = re.split(r"\s*[—–-]\s*", name, maxsplit=1)
        head_norm = tr_norm(parts[0])
        is_own = "imza gayrimenkul" in head_norm or (len(own_norm) >= 4 and own_norm in head_norm)
        if not is_own:
            return name
        return parts[1].strip() if len(parts) == 2 else ""

    def _cleanup_own_office_prefixes_conn(self, conn: sqlite3.Connection) -> int:
        fixed = 0
        rows = conn.execute(
            "SELECT id, advertiser_name, seller_type FROM review_listings WHERE advertiser_name != ''"
        ).fetchall()
        for r in rows:
            cleaned = self._clean_advertiser_name(r["advertiser_name"], r["seller_type"])
            if cleaned != (r["advertiser_name"] or ""):
                conn.execute("UPDATE review_listings SET advertiser_name = ? WHERE id = ?", (cleaned, r["id"]))
                fixed += 1
        f_rows = conn.execute(
            "SELECT id, owner_name, advertiser_name, seller_type FROM fsbo_leads WHERE owner_name != '' OR advertiser_name != ''"
        ).fetchall()
        for r in f_rows:
            cleaned_adv = self._clean_advertiser_name(r["advertiser_name"], r["seller_type"])
            cleaned_own = self._clean_advertiser_name(r["owner_name"], r["seller_type"])
            upd_fields: Dict[str, Any] = {}
            if cleaned_adv != (r["advertiser_name"] or ""):
                upd_fields["advertiser_name"] = cleaned_adv
            if cleaned_own and cleaned_own != (r["owner_name"] or ""):
                upd_fields["owner_name"] = cleaned_own
            if upd_fields:
                set_sql = ", ".join(f"{k} = ?" for k in upd_fields)
                conn.execute(f"UPDATE fsbo_leads SET {set_sql} WHERE id = ?", [*upd_fields.values(), r["id"]])
                fixed += 1
        return fixed

    def _next_property_code(self, conn: sqlite3.Connection) -> str:
        row = conn.execute("SELECT MAX(id) AS max_id FROM properties").fetchone()
        next_num = (row["max_id"] or 0) + 1001
        return f"EML-{next_num}"

    def add_property(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        norm_nb = normalize_neighborhood(data.get("neighborhood", ""))
        norm_lt = normalize_listing_type(data.get("listing_type", "")) or data["listing_type"]
        norm_rooms = normalize_rooms(data.get("rooms", ""))
        gross_sqm = int(data.get("gross_sqm", 0) or 0)
        net_sqm = int(data.get("net_sqm", 0) or 0)
        area_sqm = int(data.get("area_sqm", 0) or 0) or net_sqm or gross_sqm
        with self.connect() as conn:
            code = self._next_property_code(conn)
            cur = conn.execute(
                """
                INSERT INTO properties (
                    code, listing_type, property_type, city, district, neighborhood,
                    title, rooms, area_sqm, gross_sqm, net_sqm, floor, price, currency, features,
                    description, owner_name, owner_phone, owner_notes,
                    status, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    code,
                    norm_lt,
                    data.get("property_type", "Daire"),
                    data.get("city", ""),
                    data.get("district", ""),
                    norm_nb,
                    data["title"],
                    norm_rooms,
                    area_sqm,
                    gross_sqm,
                    net_sqm,
                    data.get("floor", ""),
                    int(data.get("price", 0) or 0),
                    data.get("currency", "TL"),
                    data.get("features", ""),
                    data.get("description", ""),
                    data.get("owner_name", ""),
                    data.get("owner_phone", ""),
                    data.get("owner_notes", ""),
                    data.get("status", "aktif"),
                    int(data.get("created_by", 0) or 0),
                    now,
                ),
            )
            prop_id = cur.lastrowid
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
        with self.connect() as conn:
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
        sql = f"SELECT * FROM properties {where_sql} ORDER BY id DESC LIMIT ?"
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

    def add_client_request(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO client_requests (
                    telegram_user_id, client_name, phone, listing_type,
                    property_type, city, district, neighborhood,
                    rooms, max_price, notes, source, created_by, active, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    int(data.get("telegram_user_id", 0) or 0),
                    data["client_name"],
                    data.get("phone", ""),
                    data["listing_type"],
                    data.get("property_type", ""),
                    data.get("city", ""),
                    data.get("district", ""),
                    data.get("neighborhood", ""),
                    data.get("rooms", ""),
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

    def _matches(self, prop: Dict[str, Any], req: Dict[str, Any]) -> bool:
        if tr_norm(str(prop.get("listing_type") or "")) != tr_norm(str(req.get("listing_type") or "")):
            return False

        req_ptype = tr_norm(req.get("property_type") or "")
        if req_ptype and req_ptype != "farketmez":
            if req_ptype != tr_norm(prop.get("property_type") or ""):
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
        if not location_text:
            return None
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT telegram_user_id, assigned_regions FROM agents WHERE status = 'approved' AND role != 'admin' AND assigned_regions != ''"
            ).fetchall()
        for r in rows:
            regs = [p.strip() for p in (r["assigned_regions"] or "").split(",") if p.strip()]
            if self._matches_any_region(location_text, regs):
                return int(r["telegram_user_id"])
        return None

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

    # -------------------- FSBO & TAKİP CRM --------------------

    def add_fsbo_lead(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        loc_parsed = parse_location_text(str(data.get("district") or ""))
        nb_std = normalize_neighborhood(data.get("neighborhood_std") or loc_parsed.get("neighborhood") or "")
        raw_ptype = str(data.get("property_type") or "").strip()
        inferred_ptype = (
            raw_ptype
            if raw_ptype and raw_ptype != "Daire"
            else normalize_property_type(
                f"{raw_ptype} {data.get('owner_name', '')} {data.get('listing_url', '')} {data.get('specs_text', '')} {data.get('notes', '')}"
            )
        )
        raw_urls = data.get("photo_urls_json") or data.get("photo_urls") or []
        if isinstance(raw_urls, str):
            try:
                raw_urls = _json.loads(raw_urls)
            except Exception:
                raw_urls = []
        clean_urls = [str(u).strip() for u in raw_urls if str(u).strip().startswith("http")][:10]
        cover = str(data.get("photo_url") or "").strip()
        if not clean_urls and cover.startswith("http"):
            clean_urls = [cover]
        if not cover and clean_urls:
            cover = clean_urls[0]

        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO fsbo_leads (
                    created_by, assigned_to, owner_name, phone, district, neighborhood, neighborhood_std,
                    property_type, price, gross_sqm, net_sqm, listing_url, photo_url, photo_urls_json,
                    external_id, specs_text, advertiser_name, seller_type,
                    next_call_at, status, notes, reminded, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    int(data.get("created_by", 0) or 0),
                    int(data.get("assigned_to", data.get("created_by", 0)) or 0),
                    data["owner_name"],
                    data.get("phone", ""),
                    data.get("district", ""),
                    nb_std,
                    nb_std,
                    inferred_ptype,
                    int(data.get("price", 0) or 0),
                    int(data.get("gross_sqm", 0) or 0),
                    int(data.get("net_sqm", 0) or 0),
                    data.get("listing_url", ""),
                    cover,
                    _json.dumps(clean_urls, ensure_ascii=False),
                    str(data.get("external_id") or "").strip(),
                    str(data.get("specs_text") or "").strip(),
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

    def list_fsbo_leads(self, only_due: bool = False, limit: int = 20) -> List[Dict[str, Any]]:
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as conn:
            if only_due:
                rows = conn.execute(
                    """
                    SELECT * FROM fsbo_leads
                    WHERE status != 'portfoye_donustu'
                      AND next_call_at != ''
                      AND next_call_at <= ?
                    ORDER BY next_call_at ASC LIMIT ?
                    """,
                    (now, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM fsbo_leads ORDER BY id DESC LIMIT ?", (limit,)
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

    def update_fsbo_lead_action(self, fsbo_id: int, status: str, next_call_at: str, note: str = "") -> None:
        with self.connect() as conn:
            if note:
                conn.execute(
                    "UPDATE fsbo_leads SET status = ?, next_call_at = ?, reminded = 0, notes = TRIM(COALESCE(notes,'') || '\n' || ?) WHERE id = ?",
                    (status, next_call_at, note, fsbo_id),
                )
            else:
                conn.execute(
                    "UPDATE fsbo_leads SET status = ?, next_call_at = ?, reminded = 0 WHERE id = ?",
                    (status, next_call_at, fsbo_id),
                )

    def match_fsbo_with_requests(self, item: Dict[str, Any], flex_ratio: float = BUDGET_FLEXIBILITY) -> List[Dict[str, Any]]:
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
        for req in self.list_client_requests(limit=80):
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
            matches.append(
                {
                    "id": req["id"],
                    "client_name": req.get("client_name") or "Müşteri",
                    "max_price": req_max,
                    "district": req.get("district") or "",
                    "rooms": req.get("rooms") or "",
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
                  AND status NOT IN ('portfoye_donustu', 'olumsuz')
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

    # -------------------- İNCELENECEK İLANLAR (TARAYICI EKLENTİSİ) --------------------

    @staticmethod
    def is_agency_item(item: Dict[str, Any]) -> bool:
        st = (item.get("status") or "").lower()
        if st == "emlak_ofisi":
            return True
        stype = (item.get("seller_type") or "").lower()
        return any(k in stype for k in ("emlak", "ofis", "firma", "mağaza", "magaza"))

    def resolve_location_two_layer(
        self,
        location_text: str = "",
        city_id: int = 0,
        town_id: int = 0,
        neighborhood_id: int = 0,
    ) -> Dict[str, str]:
        """İki katmanlı konum çözümleme: önce Sahibinden ID'leri, sonra alias/metin fallback."""
        with self.connect() as conn:
            if neighborhood_id:
                row = conn.execute(
                    "SELECT city, district, neighborhood FROM location_id_map WHERE sahibinden_neighborhood_id = ? LIMIT 1",
                    (int(neighborhood_id),),
                ).fetchone()
                if row and row["neighborhood"]:
                    return {"city": row["city"], "district": row["district"], "neighborhood": row["neighborhood"]}
            if town_id:
                row = conn.execute(
                    "SELECT city, district FROM location_id_map WHERE sahibinden_town_id = ? LIMIT 1",
                    (int(town_id),),
                ).fetchone()
                if row and row["district"]:
                    parsed = parse_location_text(location_text)
                    return {"city": row["city"], "district": row["district"], "neighborhood": parsed.get("neighborhood") or ""}
            if city_id:
                row = conn.execute(
                    "SELECT city FROM location_id_map WHERE sahibinden_city_id = ? LIMIT 1",
                    (int(city_id),),
                ).fetchone()
                if row and row["city"]:
                    parsed = parse_location_text(location_text)
                    return {"city": row["city"], "district": parsed.get("district") or "", "neighborhood": parsed.get("neighborhood") or ""}
        return parse_location_text(location_text)

    def upsert_review_listing(self, data: Dict[str, Any]) -> tuple[Dict[str, Any], bool]:
        import json as _json
        now = datetime.now().isoformat(timespec="seconds")
        url = data["url"].strip()
        ext_id = str(data.get("external_id") or "").strip()
        portal = str(data.get("portal") or "sahibinden").strip()
        seller_type_in = str(data.get("seller_type") or "").strip()
        cleaned_adv_in = self._clean_advertiser_name(str(data.get("advertiser_name") or ""), seller_type_in)
        normalized_input = {**data, "advertiser_name": cleaned_adv_in}
        raw_urls = data.get("photo_urls") or []
        if isinstance(raw_urls, str):
            try:
                raw_urls = _json.loads(raw_urls)
            except Exception:
                raw_urls = []
        clean_urls = [str(u).strip() for u in raw_urls if str(u).strip().startswith("http")][:10]
        if not clean_urls and str(data.get("photo_url") or "").strip().startswith("http"):
            clean_urls = [str(data["photo_url"]).strip()]
        urls_json = _json.dumps(clean_urls, ensure_ascii=False)
        cover_url = clean_urls[0] if clean_urls else str(data.get("photo_url") or "").strip()

        with self.connect() as conn:
            existing = None
            if ext_id:
                existing = conn.execute(
                    "SELECT * FROM review_listings WHERE url = ? OR (portal = ? AND external_id = ?)",
                    (url, portal, ext_id),
                ).fetchone()
            else:
                existing = conn.execute("SELECT * FROM review_listings WHERE url = ?", (url,)).fetchone()
            if existing:
                ex = dict(existing)
                updates: Dict[str, Any] = {}
                for field in (
                    "external_id",
                    "advertiser_name",
                    "advertiser_phone",
                    "seller_type",
                    "specs_text",
                    "location_text",
                    "listing_date",
                ):
                    val = str(normalized_input.get(field) or "").strip()
                    if val and val != ex.get(field, ""):
                        updates[field] = val
                if cover_url and cover_url != ex.get("photo_url", ""):
                    updates["photo_url"] = cover_url
                if len(clean_urls) > 1 or (clean_urls and ex.get("photo_urls_json", "[]") in ("", "[]")):
                    updates["photo_urls_json"] = urls_json
                if data.get("price") and int(data["price"]) > 0 and int(data["price"]) != int(ex.get("price") or 0):
                    updates["price"] = int(data["price"])
                for id_field in ("sahibinden_city_id", "sahibinden_town_id", "sahibinden_neighborhood_id", "gross_sqm", "net_sqm"):
                    id_val = int(data.get(id_field) or 0)
                    if id_val > 0 and id_val != int(ex.get(id_field) or 0):
                        updates[id_field] = id_val
                merged_preview = {**ex, **updates}
                if ex.get("status") in ("yeni", "inceleniyor") and self.is_agency_item(merged_preview):
                    updates["status"] = "emlak_ofisi"
                elif (
                    ex.get("status") == "emlak_ofisi"
                    and not int(ex.get("assigned_to") or 0)
                    and not ex.get("advertiser_phone")
                    and "sahibinden" in tr_norm(seller_type_in)
                ):
                    updates["status"] = "yeni"
                if updates:
                    set_sql = ", ".join(f"{k} = ?" for k in updates)
                    conn.execute(
                        f"UPDATE review_listings SET {set_sql} WHERE id = ?",
                        [*updates.values(), ex["id"]],
                    )
                    row = dict(
                        conn.execute("SELECT * FROM review_listings WHERE id = ?", (ex["id"],)).fetchone()
                    )
                    self._sync_review_row_to_fsbo(conn, row)
                    return row, False
                self._sync_review_row_to_fsbo(conn, ex)
                return ex, False
            initial_status = "emlak_ofisi" if self.is_agency_item(data) else "yeni"
            cur = conn.execute(
                """
                INSERT INTO review_listings (
                    url, portal, external_id, title, price, gross_sqm, net_sqm, location_text,
                    sahibinden_city_id, sahibinden_town_id, sahibinden_neighborhood_id,
                    listing_date, specs_text, photo_url, photo_urls_json,
                    advertiser_name, advertiser_phone, seller_type,
                    status, assigned_to, added_by, notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    url,
                    portal,
                    ext_id,
                    data.get("title", "İncelenecek İlan"),
                    int(data.get("price", 0) or 0),
                    int(data.get("gross_sqm", 0) or 0),
                    int(data.get("net_sqm", 0) or 0),
                    data.get("location_text", ""),
                    int(data.get("sahibinden_city_id") or 0),
                    int(data.get("sahibinden_town_id") or 0),
                    int(data.get("sahibinden_neighborhood_id") or 0),
                    data.get("listing_date", ""),
                    data.get("specs_text", ""),
                    cover_url,
                    urls_json,
                    cleaned_adv_in,
                    data.get("advertiser_phone", ""),
                    seller_type_in,
                    initial_status,
                    int(data.get("added_by", 0) or 0),
                    data.get("notes", ""),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM review_listings WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row), True

    def _sync_review_row_to_fsbo(self, conn: sqlite3.Connection, rv: Dict[str, Any]) -> bool:
        """review_listings kaydındaki yeni iletişim/detay bilgilerini eşleşen fsbo_leads satırlarına yansıtır."""
        import json as _json

        url = str(rv.get("url") or "").strip()
        ext_id = str(rv.get("external_id") or "").strip()
        clauses: List[str] = []
        params: List[Any] = []
        if url:
            clauses.append("listing_url = ?")
            params.append(url)
        if ext_id:
            clauses.append("external_id = ?")
            params.append(ext_id)
            if len(ext_id) >= 6:
                clauses.append("listing_url LIKE ?")
                params.append(f"%{ext_id}%")
        if not clauses:
            return False

        matches = conn.execute(
            f"SELECT * FROM fsbo_leads WHERE {' OR '.join(clauses)}",
            params,
        ).fetchall()
        if not matches:
            return False

        synced = False
        adv_phone = str(rv.get("advertiser_phone") or "").strip()
        seller_type = str(rv.get("seller_type") or "").strip()
        adv_name = self._clean_advertiser_name(str(rv.get("advertiser_name") or ""), seller_type)
        specs_text = str(rv.get("specs_text") or "").strip()
        photo_url = str(rv.get("photo_url") or "").strip()
        photo_urls_json = str(rv.get("photo_urls_json") or "").strip()
        gross_sqm = int(rv.get("gross_sqm") or 0)
        net_sqm = int(rv.get("net_sqm") or 0)
        price = int(rv.get("price") or 0)

        for row in matches:
            m = dict(row)
            f_upd: Dict[str, Any] = {}
            if adv_phone and adv_phone != (m.get("phone") or ""):
                f_upd["phone"] = adv_phone
            if adv_name:
                if adv_name != (m.get("advertiser_name") or ""):
                    f_upd["advertiser_name"] = adv_name
                cur_owner = str(m.get("owner_name") or "").strip()
                cur_norm = tr_norm(cur_owner)
                if not cur_owner or cur_norm in (
                    "ilan sahibi",
                    "mulk sahibi",
                    "sahibinden",
                    "bilinmiyor",
                ) or "imza gayrimenkul" in cur_norm:
                    f_upd["owner_name"] = adv_name
            if ext_id and ext_id != (m.get("external_id") or ""):
                f_upd["external_id"] = ext_id
            if seller_type and seller_type != (m.get("seller_type") or ""):
                f_upd["seller_type"] = seller_type
            if specs_text and specs_text != (m.get("specs_text") or ""):
                f_upd["specs_text"] = specs_text
            if photo_url and photo_url != (m.get("photo_url") or ""):
                f_upd["photo_url"] = photo_url
            if photo_urls_json and photo_urls_json not in ("", "[]"):
                try:
                    new_cnt = len(_json.loads(photo_urls_json))
                    old_cnt = len(_json.loads(m.get("photo_urls_json") or "[]"))
                except Exception:
                    new_cnt, old_cnt = 1, 0
                if new_cnt > old_cnt or (not m.get("photo_urls_json") or m.get("photo_urls_json") == "[]"):
                    f_upd["photo_urls_json"] = photo_urls_json
            if gross_sqm > 0 and gross_sqm != int(m.get("gross_sqm") or 0):
                f_upd["gross_sqm"] = gross_sqm
            if net_sqm > 0 and net_sqm != int(m.get("net_sqm") or 0):
                f_upd["net_sqm"] = net_sqm
            if price > 0 and price != int(m.get("price") or 0):
                f_upd["price"] = price

            if f_upd:
                set_sql = ", ".join(f"{k} = ?" for k in f_upd)
                conn.execute(
                    f"UPDATE fsbo_leads SET {set_sql} WHERE id = ?",
                    [*f_upd.values(), m["id"]],
                )
                synced = True
        return synced

    def _listing_detail_sig(self, url: str, portal: str, ext_id: str) -> tuple:
        u = str(url or "").strip()
        p = str(portal or "sahibinden").strip()
        eid = str(ext_id or "").strip()
        with self.connect() as conn:
            rv = None
            if eid:
                rv = conn.execute(
                    """
                    SELECT advertiser_name, advertiser_phone, seller_type, specs_text,
                           location_text, photo_url, photo_urls_json, price, gross_sqm, net_sqm
                    FROM review_listings WHERE url = ? OR (portal = ? AND external_id = ?)
                    """,
                    (u, p, eid),
                ).fetchone()
            elif u:
                rv = conn.execute(
                    """
                    SELECT advertiser_name, advertiser_phone, seller_type, specs_text,
                           location_text, photo_url, photo_urls_json, price, gross_sqm, net_sqm
                    FROM review_listings WHERE url = ?
                    """,
                    (u,),
                ).fetchone()
            clauses: List[str] = []
            params: List[Any] = []
            if u:
                clauses.append("listing_url = ?")
                params.append(u)
            if eid:
                clauses.append("external_id = ?")
                params.append(eid)
                if len(eid) >= 6:
                    clauses.append("listing_url LIKE ?")
                    params.append(f"%{eid}%")
            fs_rows = (
                conn.execute(
                    f"""
                    SELECT id, owner_name, advertiser_name, phone, seller_type, specs_text,
                           photo_url, photo_urls_json, price, gross_sqm, net_sqm
                    FROM fsbo_leads WHERE {' OR '.join(clauses)} ORDER BY id ASC
                    """,
                    params,
                ).fetchall()
                if clauses
                else []
            )
        return (tuple(rv) if rv else None, tuple(tuple(r) for r in fs_rows))

    def upsert_review_listings_batch(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        added_items: List[Dict[str, Any]] = []
        updated_items: List[Dict[str, Any]] = []
        skipped = 0
        for item in items:
            u = str(item.get("url") or "").strip()
            p = str(item.get("portal") or "sahibinden").strip()
            eid = str(item.get("external_id") or "").strip()
            before_sig = self._listing_detail_sig(u, p, eid)
            row, created = self.upsert_review_listing(item)
            if created:
                with self.connect() as conn:
                    self._sync_review_row_to_fsbo(conn, row)
                added_items.append(row)
                continue
            after_sig = self._listing_detail_sig(
                row.get("url") or u,
                row.get("portal") or p,
                row.get("external_id") or eid,
            )
            if before_sig != after_sig:
                updated_items.append(row)
            else:
                skipped += 1
        return {"added_items": added_items, "updated_items": updated_items, "skipped": skipped}

    def list_review_listings(self, status: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM review_listings WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM review_listings WHERE status NOT IN ('uygun_degil', 'emlak_ofisi') ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

    def get_review_listing(self, rev_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM review_listings WHERE id = ?", (rev_id,)).fetchone()
            return dict(row) if row else None

    def update_review_listing_status(
        self, rev_id: int, status: str, assigned_to: Optional[int] = None
    ) -> None:
        with self.connect() as conn:
            if assigned_to is not None:
                conn.execute(
                    "UPDATE review_listings SET status = ?, assigned_to = ? WHERE id = ?",
                    (status, int(assigned_to), rev_id),
                )
            else:
                conn.execute("UPDATE review_listings SET status = ? WHERE id = ?", (status, rev_id))

    def get_stats(self) -> Dict[str, int]:
        with self.connect() as conn:
            active_props = conn.execute(
                "SELECT COUNT(*) FROM properties WHERE status = 'aktif'"
            ).fetchone()[0]
            total_props = conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
            active_reqs = conn.execute(
                "SELECT COUNT(*) FROM client_requests WHERE active = 1"
            ).fetchone()[0]
            seller_leads = conn.execute(
                "SELECT COUNT(*) FROM seller_leads WHERE status != 'kapali'"
            ).fetchone()[0]
            fsbo_open = conn.execute(
                "SELECT COUNT(*) FROM fsbo_leads WHERE status != 'portfoye_donustu'"
            ).fetchone()[0]
        return {
            "active_properties": active_props,
            "total_properties": total_props,
            "active_requests": active_reqs,
            "seller_leads": seller_leads,
            "fsbo_open": fsbo_open,
        }


db = Database()
