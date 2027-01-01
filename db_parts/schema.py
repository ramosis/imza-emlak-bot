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
    photos_should_upgrade,
    rooms_match,
    tr_norm,
)


class SchemaMixin:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.init_db()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA cache_size = -16000;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.connect() as conn:
            try:
                conn.execute("PRAGMA journal_mode = WAL;")
                conn.execute("PRAGMA synchronous = NORMAL;")
            except Exception:
                pass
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
                    lang TEXT DEFAULT 'tr',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS fsbo_leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_by INTEGER DEFAULT 0,
                    assigned_to INTEGER DEFAULT 0,
                    title TEXT DEFAULT '',
                    owner_name TEXT NOT NULL,
                    phone TEXT DEFAULT '',
                    district TEXT DEFAULT '',
                    property_type TEXT DEFAULT 'Daire',
                    price INTEGER DEFAULT 0,
                    listing_url TEXT DEFAULT '',
                    portal TEXT DEFAULT 'sahibinden',
                    listing_date TEXT DEFAULT '',
                    sahibinden_city_id INTEGER DEFAULT 0,
                    sahibinden_town_id INTEGER DEFAULT 0,
                    sahibinden_neighborhood_id INTEGER DEFAULT 0,
                    photo_url TEXT DEFAULT '',
                    next_call_at TEXT DEFAULT '',
                    status TEXT DEFAULT 'yeni',          -- yeni | ulasilamadi | tekrar_ara | gorusuldu | olumsuz | eski_musteri | randevu | emlak_ofisi | portfoye_donustu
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

                CREATE TABLE IF NOT EXISTS music_tracks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    telegram_file_id TEXT NOT NULL,
                    channel_message_id INTEGER DEFAULT 0,
                    duration INTEGER DEFAULT 0,
                    is_default INTEGER DEFAULT 0,
                    added_by INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS fsbo_activity_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fsbo_id INTEGER NOT NULL,
                    agent_id INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    status_after TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT DEFAULT ''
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

                CREATE TABLE IF NOT EXISTS contacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone_norm TEXT UNIQUE NOT NULL,
                    phone_display TEXT DEFAULT '',
                    full_name TEXT DEFAULT '',
                    role_tag TEXT DEFAULT 'fsbo',
                    is_blacklisted INTEGER DEFAULT 0,
                    blacklist_reason TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    created_by INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_contacts_phone ON contacts(phone_norm);
                CREATE INDEX IF NOT EXISTS idx_contacts_bl ON contacts(is_blacklisted);

                CREATE TABLE IF NOT EXISTS listing_price_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type TEXT NOT NULL,       -- fsbo | property
                    entity_id INTEGER NOT NULL,
                    price INTEGER NOT NULL,
                    recorded_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_price_hist_entity
                    ON listing_price_history(entity_type, entity_id, id);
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
            if "dues" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN dues INTEGER DEFAULT 0")
            if "building_age" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN building_age TEXT DEFAULT ''")
            if "heating" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN heating TEXT DEFAULT ''")
            if "ada_no" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN ada_no TEXT DEFAULT ''")
            if "parsel_no" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN parsel_no TEXT DEFAULT ''")
            if "zoning_status" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN zoning_status TEXT DEFAULT ''")
            if "builder_name" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN builder_name TEXT DEFAULT ''")
            if "price_updated_at" not in prop_cols:
                conn.execute("ALTER TABLE properties ADD COLUMN price_updated_at TEXT DEFAULT ''")
            conn.execute("UPDATE properties SET property_type = 'İş Yeri' WHERE property_type = 'İşyeri'")
            conn.execute(
                "UPDATE properties SET price_updated_at = created_at WHERE COALESCE(price_updated_at, '') = ''"
            )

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
            if "min_sqm" not in req_cols:
                conn.execute("ALTER TABLE client_requests ADD COLUMN min_sqm INTEGER DEFAULT 0")
            if "max_sqm" not in req_cols:
                conn.execute("ALTER TABLE client_requests ADD COLUMN max_sqm INTEGER DEFAULT 0")
            if "sqm_mode" not in req_cols:
                conn.execute("ALTER TABLE client_requests ADD COLUMN sqm_mode TEXT DEFAULT 'net'")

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
            if "lang" not in agent_cols:
                conn.execute("ALTER TABLE agents ADD COLUMN lang TEXT DEFAULT 'tr'")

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
            if "title" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN title TEXT DEFAULT ''")
            if "listing_date" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN listing_date TEXT DEFAULT ''")
            if "portal" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN portal TEXT DEFAULT 'sahibinden'")
            if "sahibinden_city_id" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN sahibinden_city_id INTEGER DEFAULT 0")
            if "sahibinden_town_id" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN sahibinden_town_id INTEGER DEFAULT 0")
            if "sahibinden_neighborhood_id" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN sahibinden_neighborhood_id INTEGER DEFAULT 0")
            if "lat" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN lat REAL DEFAULT 0")
            if "lng" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN lng REAL DEFAULT 0")
            if "building_age" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN building_age TEXT DEFAULT ''")
            if "in_site" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN in_site INTEGER DEFAULT 0")
            if "builder_name" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN builder_name TEXT DEFAULT ''")
            if "description" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN description TEXT DEFAULT ''")
            if "zoning_status" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN zoning_status TEXT DEFAULT ''")
            if "kaks_emsal" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN kaks_emsal TEXT DEFAULT ''")
            if "gabari" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN gabari TEXT DEFAULT ''")
            if "deed_status" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN deed_status TEXT DEFAULT ''")
            if "ada_no" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN ada_no TEXT DEFAULT ''")
            if "parsel_no" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN parsel_no TEXT DEFAULT ''")
            if "price_updated_at" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN price_updated_at TEXT DEFAULT ''")
            if "est_value_low" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN est_value_low INTEGER DEFAULT 0")
            if "est_value_mid" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN est_value_mid INTEGER DEFAULT 0")
            if "est_value_high" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN est_value_high INTEGER DEFAULT 0")
            if "est_delta_pct" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN est_delta_pct INTEGER DEFAULT 0")
            if "est_bench_label" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN est_bench_label TEXT DEFAULT ''")
            if "est_updated_at" not in fsbo_cols:
                conn.execute("ALTER TABLE fsbo_leads ADD COLUMN est_updated_at TEXT DEFAULT ''")
            conn.execute(
                "UPDATE fsbo_leads SET price_updated_at = created_at WHERE COALESCE(price_updated_at, '') = ''"
            )
            try:
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_fsbo_external_id ON fsbo_leads(external_id)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_fsbo_listing_url ON fsbo_leads(listing_url)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_fsbo_status_price ON fsbo_leads(status, price)"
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
            self._migrate_review_to_fsbo_conn(conn)
            self._sanitize_fsbo_photos_conn(conn)
            self._cleanup_own_office_prefixes_conn(conn)

    def _migrate_review_to_fsbo_conn(self, conn: sqlite3.Connection) -> int:
        """Eski review_listings kayıtlarını tek seferde fsbo_leads içine idempotent taşır."""
        rows = conn.execute("SELECT * FROM review_listings ORDER BY id ASC").fetchall()
        if not rows:
            return 0
        status_map = {
            "": "yeni",
            "yeni": "yeni",
            "inceleniyor": "yeni",
            "emlak_ofisi": "emlak_ofisi",
            "uygun_degil": "olumsuz",
            "arandi": "gorusuldu",
            "iletisime_gecildi": "gorusuldu",
            "yeniden_arama": "tekrar_ara",
            "ulasilamadi": "ulasilamadi",
            "fsbo_aktarildi": "yeni",
            "portfoy_oldu": "portfoye_donustu",
        }
        migrated = 0
        for r in rows:
            rv = dict(r)
            url = str(rv.get("url") or "").strip().split("?")[0].rstrip("/")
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
            existing = (
                conn.execute(
                    f"SELECT * FROM fsbo_leads WHERE {' OR '.join(clauses)} ORDER BY id ASC LIMIT 1",
                    params,
                ).fetchone()
                if clauses
                else None
            )
            clean_photos = clean_listing_photo_urls(rv.get("photo_urls_json") or "[]", str(rv.get("photo_url") or ""))
            cover_photo = clean_photos[0] if clean_photos else ""
            photos_json = _json.dumps(clean_photos, ensure_ascii=False)
            rv_title = str(rv.get("title") or "").strip()
            rv_seller = str(rv.get("seller_type") or "").strip()
            rv_adv = self._clean_advertiser_name(str(rv.get("advertiser_name") or ""), rv_seller)
            rv_phone = str(rv.get("advertiser_phone") or "").strip()
            rv_specs = str(rv.get("specs_text") or "").strip()
            rv_loc = str(rv.get("location_text") or "").strip()
            loc_parsed = parse_location_text(rv_loc)
            nb_std = normalize_neighborhood(loc_parsed.get("neighborhood") or "")
            if existing:
                ex = dict(existing)
                upd: Dict[str, Any] = {}
                for f_key, val in (
                    ("title", rv_title),
                    ("listing_date", str(rv.get("listing_date") or "").strip()),
                    ("portal", str(rv.get("portal") or "sahibinden").strip()),
                    ("external_id", ext_id),
                    ("advertiser_name", rv_adv),
                    ("seller_type", rv_seller),
                    ("specs_text", rv_specs),
                    ("district", rv_loc),
                    ("neighborhood", nb_std),
                    ("neighborhood_std", nb_std),
                ):
                    if val and not str(ex.get(f_key) or "").strip():
                        upd[f_key] = val
                if rv_phone and not str(ex.get("phone") or "").strip():
                    upd["phone"] = rv_phone
                for num_k in ("price", "gross_sqm", "net_sqm", "sahibinden_city_id", "sahibinden_town_id", "sahibinden_neighborhood_id"):
                    nv = int(rv.get(num_k) or 0)
                    if nv > 0 and int(ex.get(num_k) or 0) <= 0:
                        upd[num_k] = nv
                if photos_should_upgrade(ex.get("photo_urls_json") or "[]", clean_photos, str(ex.get("photo_url") or ""), cover_photo):
                    upd["photo_urls_json"] = photos_json
                    upd["photo_url"] = cover_photo
                if upd:
                    set_sql = ", ".join(f"{k} = ?" for k in upd)
                    conn.execute(f"UPDATE fsbo_leads SET {set_sql} WHERE id = ?", [*upd.values(), ex["id"]])
                    migrated += 1
                continue

            mapped_status = status_map.get((rv.get("status") or "").lower(), "yeni")
            if mapped_status == "yeni" and any(k in rv_seller.lower() for k in ("emlak", "ofis", "firma", "mağaza", "magaza")):
                mapped_status = "emlak_ofisi"
            inferred_ptype = normalize_property_type(f"{rv_title} {url} {rv_specs}")
            owner_display = rv_adv or rv_title[:60] or "İlan Sahibi"
            conn.execute(
                """
                INSERT INTO fsbo_leads (
                    created_by, assigned_to, title, owner_name, phone, district, neighborhood, neighborhood_std,
                    property_type, price, gross_sqm, net_sqm, listing_url, portal, listing_date,
                    sahibinden_city_id, sahibinden_town_id, sahibinden_neighborhood_id,
                    photo_url, photo_urls_json, external_id, specs_text, advertiser_name, seller_type,
                    next_call_at, status, notes, reminded, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, 0, ?)
                """,
                (
                    int(rv.get("added_by") or 0),
                    int(rv.get("assigned_to") or 0),
                    rv_title,
                    owner_display,
                    rv_phone,
                    rv_loc,
                    nb_std,
                    nb_std,
                    inferred_ptype,
                    int(rv.get("price") or 0),
                    int(rv.get("gross_sqm") or 0),
                    int(rv.get("net_sqm") or 0),
                    url,
                    str(rv.get("portal") or "sahibinden").strip(),
                    str(rv.get("listing_date") or "").strip(),
                    int(rv.get("sahibinden_city_id") or 0),
                    int(rv.get("sahibinden_town_id") or 0),
                    int(rv.get("sahibinden_neighborhood_id") or 0),
                    cover_photo,
                    photos_json,
                    ext_id,
                    rv_specs,
                    rv_adv,
                    rv_seller,
                    mapped_status,
                    str(rv.get("notes") or "").strip(),
                    str(rv.get("created_at") or datetime.now().isoformat(timespec="seconds")),
                ),
            )
            migrated += 1
        return migrated

    def _sanitize_fsbo_photos_conn(self, conn: sqlite3.Connection) -> int:
        fixed = 0
        rows = conn.execute(
            "SELECT id, photo_url, photo_urls_json FROM fsbo_leads WHERE photo_url != '' OR photo_urls_json NOT IN ('', '[]')"
        ).fetchall()
        for r in rows:
            clean = clean_listing_photo_urls(r["photo_urls_json"] or "[]", str(r["photo_url"] or ""))
            new_cover = clean[0] if clean else ""
            new_json = _json.dumps(clean, ensure_ascii=False)
            if new_cover != (r["photo_url"] or "") or new_json != (r["photo_urls_json"] or "[]"):
                conn.execute(
                    "UPDATE fsbo_leads SET photo_url = ?, photo_urls_json = ? WHERE id = ?",
                    (new_cover, new_json, r["id"]),
                )
                fixed += 1
        return fixed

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

    @staticmethod
    def _record_price_point_conn(
        conn: sqlite3.Connection,
        entity_type: str,
        entity_id: int,
        price: int,
        recorded_at: Optional[str] = None,
    ) -> bool:
        """Fiyat geçmişine yalnızca fiyat > 0 ve son kayıttan farklıysa yeni nokta ekler."""
        p_int = int(price or 0)
        if p_int <= 0 or int(entity_id or 0) <= 0:
            return False
        ts = recorded_at or datetime.now().isoformat(timespec="seconds")
        last = conn.execute(
            """
            SELECT price FROM listing_price_history
            WHERE entity_type = ? AND entity_id = ?
            ORDER BY id DESC LIMIT 1
            """,
            (entity_type, int(entity_id)),
        ).fetchone()
        if last and int(last["price"]) == p_int:
            return False
        conn.execute(
            """
            INSERT INTO listing_price_history (entity_type, entity_id, price, recorded_at)
            VALUES (?, ?, ?, ?)
            """,
            (entity_type, int(entity_id), p_int, ts),
        )
        return True

    def get_price_history(
        self, entity_type: str, entity_id: int, limit: int = 12
    ) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT price, recorded_at FROM listing_price_history
                WHERE entity_type = ? AND entity_id = ?
                ORDER BY id ASC LIMIT ?
                """,
                (entity_type, int(entity_id), int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_price_change_map(
        self, entity_type: str, entity_ids: List[int]
    ) -> Dict[int, Dict[str, Any]]:
        """Birden fazla kayıt için toplu fiyat değişim özeti döndürür (N+1 önler)."""
        clean_ids = sorted({int(i) for i in entity_ids if int(i or 0) > 0})
        if not clean_ids:
            return {}
        placeholders = ",".join("?" for _ in clean_ids)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT entity_id, price, recorded_at FROM listing_price_history
                WHERE entity_type = ? AND entity_id IN ({placeholders})
                ORDER BY entity_id ASC, id ASC
                """,
                [entity_type, *clean_ids],
            ).fetchall()
        grouped: Dict[int, List[Dict[str, Any]]] = {}
        for r in rows:
            grouped.setdefault(int(r["entity_id"]), []).append(
                {"price": int(r["price"]), "recorded_at": str(r["recorded_at"] or "")}
            )
        out: Dict[int, Dict[str, Any]] = {}
        for eid, pts in grouped.items():
            if len(pts) < 2:
                continue
            first_p = pts[0]["price"]
            prev_p = pts[-2]["price"]
            cur_p = pts[-1]["price"]
            if prev_p <= 0 or prev_p == cur_p:
                continue
            delta_pct = round(((cur_p - prev_p) / float(prev_p)) * 100.0)
            out[eid] = {
                "first_price": first_p,
                "prev_price": prev_p,
                "current_price": cur_p,
                "delta_pct": int(delta_pct),
                "count": len(pts),
                "last_updated": pts[-1]["recorded_at"][:10],
            }
        return out

