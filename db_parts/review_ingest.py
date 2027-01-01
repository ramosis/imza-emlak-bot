from __future__ import annotations

import json as _json
import re
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional

from services.hook_extractor import extract_listing_hooks
from services.normalizer import (
    PROPERTY_CATEGORY_GROUPS,
    clean_listing_photo_urls,
    get_fsbo_missing_bits,
    normalize_neighborhood,
    normalize_property_type,
    parse_location_text,
    photos_should_upgrade,
    tr_norm,
)

_EMPTY_META_VALUES = {"", "-", "belirtilmemis", "bilinmiyor", "yok", "seciniz"}


def _clean_land_meta(val: Any, max_len: int = 80) -> str:
    txt = re.sub(r"\s+", " ", str(val or "").strip())[:max_len]
    if tr_norm(txt) in _EMPTY_META_VALUES or "belirtilmemis" in tr_norm(txt):
        return ""
    return txt

_PLACEHOLDER_OWNERS = {
    "",
    "ilan sahibi",
    "mulk sahibi",
    "sahibinden",
    "bilinmiyor",
    "incelenecek ilan",
    "fsbo ilani",
}


class ReviewIngestMixin:
    # -------------------- DOĞRUDAN FSBO ALIMI (TARAYICI EKLENTİSİ & LİNK) --------------------

    @staticmethod
    def is_agency_item(item: Dict[str, Any]) -> bool:
        st = (item.get("status") or "").lower()
        if st == "emlak_ofisi":
            return True
        stype = tr_norm(item.get("seller_type") or "")
        return any(
            k in stype
            for k in ("emlak", "ofis", "firma", "magaza", "banka", "insaat", "muteahhit", "turizm")
        )

    @staticmethod
    def get_agency_missing_bits(item: Dict[str, Any]) -> List[str]:
        """Piyasa Radarı için ofis ilanında eksik olan detay alanlarını döndürür (telefon gerekmez)."""
        miss: List[str] = []
        pt_norm = normalize_property_type(
            f"{item.get('property_type') or ''} {item.get('title') or ''} {item.get('listing_url') or ''}"
        )
        is_land = pt_norm in PROPERTY_CATEGORY_GROUPS["arsa"]
        if is_land:
            has_land_meta = any(
                str(item.get(k) or "").strip()
                for k in ("zoning_status", "deed_status", "ada_no", "parsel_no", "kaks_emsal")
            )
            if not has_land_meta:
                miss.append("imar/tapu")
        else:
            if not int(item.get("net_sqm") or 0):
                miss.append("net m²")
            if not str(item.get("building_age") or "").strip():
                miss.append("yaş")
        if not str(item.get("description") or "").strip():
            miss.append("açıklama")
        lat = float(item.get("lat") or 0)
        lng = float(item.get("lng") or 0)
        if not (35.0 <= lat <= 43.0 and 25.0 <= lng <= 46.0):
            miss.append("konum")
        return miss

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

    @staticmethod
    def _find_fsbo_by_url_or_ext(conn: sqlite3.Connection, url: str, ext_id: str) -> Optional[sqlite3.Row]:
        u = str(url or "").strip().split("?")[0].rstrip("/")
        eid = str(ext_id or "").strip()
        # Önce B-Tree indeksli kesin aramalar (OR + LIKE tam tablo taramasını önler)
        if eid:
            row = conn.execute(
                "SELECT * FROM fsbo_leads WHERE external_id = ? ORDER BY id ASC LIMIT 1",
                (eid,),
            ).fetchone()
            if row:
                return row
        if u:
            row = conn.execute(
                "SELECT * FROM fsbo_leads WHERE listing_url = ? ORDER BY id ASC LIMIT 1",
                (u,),
            ).fetchone()
            if row:
                return row
        if eid and len(eid) >= 6:
            return conn.execute(
                "SELECT * FROM fsbo_leads WHERE listing_url LIKE ? ORDER BY id ASC LIMIT 1",
                (f"%{eid}%",),
            ).fetchone()
        return None

    def upsert_fsbo_ingest(
        self,
        data: Dict[str, Any],
        defer_est: bool = False,
        conn_override: Optional[sqlite3.Connection] = None,
    ) -> tuple[Dict[str, Any], bool]:
        """Tarayıcı eklentisinden veya sohbetten gelen ilanı doğrudan fsbo_leads'e yazar/günceller."""
        now = datetime.now().isoformat(timespec="seconds")
        raw_url = str(data.get("url") or data.get("listing_url") or "").strip()
        url = raw_url.split("?")[0].rstrip("/")
        ext_id = str(data.get("external_id") or "").strip()
        portal = str(data.get("portal") or "sahibinden").strip()
        seller_type_in = str(data.get("seller_type") or "").strip()
        cleaned_adv = self._clean_advertiser_name(
            str(data.get("advertiser_name") or data.get("owner_name") or ""), seller_type_in
        )
        adv_phone = str(data.get("advertiser_phone") or data.get("phone") or "").strip()
        title_in = str(data.get("title") or "").strip()
        loc_in = str(data.get("location_text") or data.get("district") or "").strip()
        loc_parsed = parse_location_text(loc_in)
        nb_std = normalize_neighborhood(data.get("neighborhood_std") or data.get("neighborhood") or loc_parsed.get("neighborhood") or "")
        specs_in = str(data.get("specs_text") or "").strip()
        desc_in = str(data.get("description") or "").strip()[:1800]
        listing_date_in = str(data.get("listing_date") or "").strip()
        inferred_ptype = normalize_property_type(
            f"{data.get('property_type', '')} {title_in} {url} {specs_in}"
        )
        hook_meta = extract_listing_hooks(
            {
                "title": title_in,
                "specs_text": specs_in,
                "description": desc_in,
                "building_age": data.get("building_age") or "",
                "in_site": data.get("in_site") or 0,
                "builder_name": data.get("builder_name") or "",
            }
        )
        eff_in_site = 1 if (int(data.get("in_site") or 0) == 1 or hook_meta["in_site"]) else 0
        eff_builder = str(data.get("builder_name") or "").strip()[:60] or hook_meta["builder_name"]

        clean_urls = clean_listing_photo_urls(
            data.get("photo_urls_json") or data.get("photo_urls") or [],
            str(data.get("photo_url") or ""),
        )
        urls_json = _json.dumps(clean_urls, ensure_ascii=False)
        cover_url = clean_urls[0] if clean_urls else ""

        if conn_override is not None:
            return self._upsert_fsbo_ingest_conn(conn_override, data, defer_est=defer_est)
        with self.connect() as conn:
            out_row, created = self._upsert_fsbo_ingest_conn(conn, data, defer_est=defer_est)
            need_est = (not defer_est) and bool(out_row) and (
                created
                or not int(out_row.get("est_value_mid") or 0)
                or int(out_row.get("price") or 0) > 0 and bool(out_row.pop("_changed_est_fields", False))
            )
        if out_row:
            out_row.pop("_changed_est_fields", None)
        if need_est:
            out_row = self._post_refresh_fsbo_est(out_row)
        return out_row, created

    def _upsert_fsbo_ingest_conn(
        self,
        conn: sqlite3.Connection,
        data: Dict[str, Any],
        defer_est: bool = False,
    ) -> tuple[Dict[str, Any], bool]:
        """Tarayıcı eklentisinden veya sohbetten gelen ilanı mevcut transaction içinde fsbo_leads'e yazar/günceller."""
        now = datetime.now().isoformat(timespec="seconds")
        raw_url = str(data.get("url") or data.get("listing_url") or "").strip()
        url = raw_url.split("?")[0].rstrip("/")
        ext_id = str(data.get("external_id") or "").strip()
        portal = str(data.get("portal") or "sahibinden").strip()
        seller_type_in = str(data.get("seller_type") or "").strip()
        cleaned_adv = self._clean_advertiser_name(
            str(data.get("advertiser_name") or data.get("owner_name") or ""), seller_type_in
        )
        adv_phone = str(data.get("advertiser_phone") or data.get("phone") or "").strip()
        title_in = str(data.get("title") or "").strip()
        loc_in = str(data.get("location_text") or data.get("district") or "").strip()
        loc_parsed = parse_location_text(loc_in)
        nb_std = normalize_neighborhood(data.get("neighborhood_std") or data.get("neighborhood") or loc_parsed.get("neighborhood") or "")
        specs_in = str(data.get("specs_text") or "").strip()
        desc_in = str(data.get("description") or "").strip()[:1800]
        listing_date_in = str(data.get("listing_date") or "").strip()
        inferred_ptype = normalize_property_type(
            f"{data.get('property_type', '')} {title_in} {url} {specs_in}"
        )
        hook_meta = extract_listing_hooks(
            {
                "title": title_in,
                "specs_text": specs_in,
                "description": desc_in,
                "building_age": data.get("building_age") or "",
                "in_site": data.get("in_site") or 0,
                "builder_name": data.get("builder_name") or "",
            }
        )
        eff_in_site = 1 if (int(data.get("in_site") or 0) == 1 or hook_meta["in_site"]) else 0
        eff_builder = str(data.get("builder_name") or "").strip()[:60] or hook_meta["builder_name"]

        clean_urls = clean_listing_photo_urls(
            data.get("photo_urls_json") or data.get("photo_urls") or [],
            str(data.get("photo_url") or ""),
        )
        urls_json = _json.dumps(clean_urls, ensure_ascii=False)
        cover_url = clean_urls[0] if clean_urls else ""

        existing = self._find_fsbo_by_url_or_ext(conn, url, ext_id)
        title_norm_chk = tr_norm(title_in)
        is_inactive = (
            bool(data.get("is_inactive"))
            or "yayinda degil" in tr_norm(seller_type_in)
            or "aradiginiz sayfa artik bulunamiyor" in title_norm_chk
            or "aradiginiz sayfa bulunamadi" in title_norm_chk
            or "ilan yayinda degil" in title_norm_chk
        )
        if is_inactive:
            if not existing:
                return {}, False
            ex = dict(existing)
            cur_phone = str(ex.get("phone") or "").strip()
            has_real_phone = bool(cur_phone) and "gizli" not in tr_norm(cur_phone)
            upd_in: Dict[str, Any] = {}
            if (ex.get("seller_type") or "") != "Yayında Değil":
                upd_in["seller_type"] = "Yayında Değil"
            note_tag = "🔴 İlan yayından kalktı (arama fırsatı)" if has_real_phone else "🔴 İlan yayından kalktı (tel yok)"
            cur_notes = str(ex.get("notes") or "")
            if "yayından kalktı" not in cur_notes.lower():
                upd_in["notes"] = f"{cur_notes}\n{note_tag}".strip()
            if not has_real_phone:
                if ex.get("status") != "yayinda_degil":
                    upd_in["status"] = "yayinda_degil"
                    upd_in["next_call_at"] = ""
            if upd_in:
                set_sql = ", ".join(f"{k} = ?" for k in upd_in)
                conn.execute(
                    f"UPDATE fsbo_leads SET {set_sql} WHERE id = ?",
                    [*upd_in.values(), ex["id"]],
                )
                row = conn.execute("SELECT * FROM fsbo_leads WHERE id = ?", (ex["id"],)).fetchone()
                return dict(row), False
            return ex, False
        if existing:
            ex = dict(existing)
            updates: Dict[str, Any] = {}

            if url and url != (ex.get("listing_url") or ""):
                if not ex.get("listing_url") or len(url) > len(ex.get("listing_url") or ""):
                    updates["listing_url"] = url

            for field, val in (
                ("external_id", ext_id),
                ("portal", portal),
                ("title", title_in),
                ("description", desc_in),
                ("listing_date", listing_date_in),
                ("advertiser_name", cleaned_adv),
                ("seller_type", seller_type_in),
                ("specs_text", specs_in),
                ("district", loc_in),
            ):
                if val and val != str(ex.get(field) or "").strip():
                    # Arama listesindeki kısa özellik/konum yerine detay sayfasındaki tam veriyi koru
                    if field == "specs_text" and len(val) < len(str(ex.get(field) or "")) and "net:" in str(ex.get(field) or "").lower():
                        continue
                    if field == "district" and val.count("/") < str(ex.get(field) or "").count("/"):
                        continue
                    updates[field] = val

            if nb_std and nb_std != str(ex.get("neighborhood_std") or "").strip():
                updates["neighborhood"] = nb_std
                updates["neighborhood_std"] = nb_std

            if inferred_ptype and inferred_ptype != "Daire" and inferred_ptype != ex.get("property_type"):
                updates["property_type"] = inferred_ptype

            # Telefon: boşsa veya sadece 'Gizli' iken gerçek numara geldiyse güncelle
            cur_phone = str(ex.get("phone") or "").strip()
            if adv_phone and adv_phone != cur_phone:
                if not cur_phone or ("gizli" in cur_phone.lower() and "gizli" not in adv_phone.lower()):
                    updates["phone"] = adv_phone

            # İlan sahibi adı: gerçek advertiser_name gelmişse yer tutucu/başlık yerine yaz (başlık zaten `title` kolonunda korunur)
            cur_owner = str(ex.get("owner_name") or "").strip()
            cur_owner_norm = tr_norm(cur_owner)
            old_title_norm = tr_norm(str(ex.get("title") or ""))
            if cleaned_adv and cleaned_adv != cur_owner:
                if (
                    not cur_owner
                    or cur_owner_norm in _PLACEHOLDER_OWNERS
                    or "imza gayrimenkul" in cur_owner_norm
                    or (old_title_norm and cur_owner_norm == old_title_norm[:len(cur_owner_norm)])
                ):
                    updates["owner_name"] = cleaned_adv
            elif title_in and not cur_owner:
                updates["owner_name"] = title_in[:60]

            if photos_should_upgrade(
                ex.get("photo_urls_json") or "[]",
                clean_urls,
                str(ex.get("photo_url") or ""),
                cover_url,
            ):
                updates["photo_urls_json"] = urls_json
                updates["photo_url"] = cover_url

            price_in = int(data.get("price") or 0)
            old_price = int(ex.get("price") or 0)
            price_changed = False
            if price_in > 0:
                if price_in != old_price:
                    updates["price"] = price_in
                    updates["price_updated_at"] = now
                    price_changed = True
                elif (ex.get("price_updated_at") or "")[:10] != now[:10]:
                    # İlan bugün tekrar doğrulandı; fiyatın güncellik tarihini tazele
                    updates["price_updated_at"] = now

            for num_field in (
                "gross_sqm",
                "net_sqm",
                "sahibinden_city_id",
                "sahibinden_town_id",
                "sahibinden_neighborhood_id",
            ):
                n_val = int(data.get(num_field) or 0)
                if n_val > 0 and n_val != int(ex.get(num_field) or 0):
                    updates[num_field] = n_val

            try:
                lat_in = float(data.get("lat") or 0)
                lng_in = float(data.get("lng") or 0)
            except (TypeError, ValueError):
                lat_in, lng_in = 0.0, 0.0
            if 35.0 <= lat_in <= 43.0 and 25.0 <= lng_in <= 46.0:
                if lat_in != float(ex.get("lat") or 0) or lng_in != float(ex.get("lng") or 0):
                    updates["lat"] = round(lat_in, 6)
                    updates["lng"] = round(lng_in, 6)

            for meta_str, mv_raw in (
                ("building_age", str(data.get("building_age") or "").strip()[:30]),
                ("builder_name", eff_builder),
                ("zoning_status", _clean_land_meta(data.get("zoning_status"), 80)),
                ("kaks_emsal", _clean_land_meta(data.get("kaks_emsal"), 40)),
                ("gabari", _clean_land_meta(data.get("gabari"), 40)),
                ("deed_status", _clean_land_meta(data.get("deed_status"), 60)),
                ("ada_no", _clean_land_meta(data.get("ada_no"), 30)),
                ("parsel_no", _clean_land_meta(data.get("parsel_no"), 30)),
            ):
                if mv_raw and mv_raw != str(ex.get(meta_str) or "").strip():
                    updates[meta_str] = mv_raw
            if eff_in_site == 1 and int(ex.get("in_site") or 0) != 1:
                updates["in_site"] = 1

            merged_preview = {**ex, **updates}
            eff_phone_upd = str(merged_preview.get("phone") or "").strip()
            if eff_phone_upd and hasattr(self, "_upsert_contact_conn"):
                rtag_u = "agency" if self.is_agency_item(merged_preview) else "fsbo"
                self._upsert_contact_conn(
                    conn,
                    eff_phone_upd,
                    full_name=str(merged_preview.get("advertiser_name") or merged_preview.get("owner_name") or ""),
                    role_tag=rtag_u,
                )
            if ex.get("status") == "yeni" and self.is_agency_item(merged_preview):
                updates["status"] = "emlak_ofisi"
            elif (
                ex.get("status") == "emlak_ofisi"
                and not int(ex.get("assigned_to") or 0)
                and not cur_phone
                and "sahibinden" in tr_norm(seller_type_in)
            ):
                updates["status"] = "yeni"

            if eff_phone_upd and (updates.get("status") or ex.get("status")) == "yeni":
                from db_parts.contacts import normalize_phone_key

                pkey = normalize_phone_key(eff_phone_upd)
                if pkey:
                    bl = conn.execute(
                        "SELECT blacklist_reason FROM contacts WHERE phone_norm = ? AND is_blacklisted = 1 LIMIT 1",
                        (pkey,),
                    ).fetchone()
                    if bl:
                        updates["status"] = "olumsuz"
                        bl_tag = f"🚫 Kara Liste{(': ' + bl['blacklist_reason']) if bl['blacklist_reason'] else ''}"
                        cur_n = str(ex.get("notes") or "")
                        if bl_tag not in cur_n:
                            updates["notes"] = f"{cur_n}\n{bl_tag}".strip()

            if updates:
                set_sql = ", ".join(f"{k} = ?" for k in updates)
                conn.execute(
                    f"UPDATE fsbo_leads SET {set_sql} WHERE id = ?",
                    [*updates.values(), ex["id"]],
                )
                if price_changed:
                    if old_price > 0:
                        old_ts = str(ex.get("price_updated_at") or ex.get("created_at") or now)
                        self._record_price_point_conn(conn, "fsbo", int(ex["id"]), old_price, old_ts)
                    self._record_price_point_conn(conn, "fsbo", int(ex["id"]), price_in, now)
                row = conn.execute("SELECT * FROM fsbo_leads WHERE id = ?", (ex["id"],)).fetchone()
                out_row = dict(row)
            else:
                out_row = ex
            need_est = (not defer_est) and (
                any(
                    k in updates for k in ("price", "net_sqm", "gross_sqm", "neighborhood_std", "building_age", "property_type")
                )
                or not int(out_row.get("est_value_mid") or 0)
            )
            if need_est:
                out_row["_changed_est_fields"] = True
            return out_row, False

        initial_status = "emlak_ofisi" if self.is_agency_item({**data, "seller_type": seller_type_in}) else "yeni"
        owner_display = cleaned_adv or title_in[:60] or "İlan Sahibi"
        notes_ins = str(data.get("notes") or "").strip()
        if adv_phone and hasattr(self, "_upsert_contact_conn"):
            self._upsert_contact_conn(
                conn,
                adv_phone,
                full_name=cleaned_adv,
                role_tag="agency" if initial_status == "emlak_ofisi" else "fsbo",
            )
            if initial_status == "yeni":
                from db_parts.contacts import normalize_phone_key

                pkey_ins = normalize_phone_key(adv_phone)
                if pkey_ins:
                    bl_ins = conn.execute(
                        "SELECT blacklist_reason FROM contacts WHERE phone_norm = ? AND is_blacklisted = 1 LIMIT 1",
                        (pkey_ins,),
                    ).fetchone()
                    if bl_ins:
                        initial_status = "olumsuz"
                        bl_tag = f"🚫 Kara Liste{(': ' + bl_ins['blacklist_reason']) if bl_ins['blacklist_reason'] else ''}"
                        notes_ins = f"{notes_ins}\n{bl_tag}".strip()
        assigned_to = int(data.get("assigned_to") or 0)
        created_by = int(data.get("added_by") or data.get("created_by") or 0)
        try:
            lat_ins = float(data.get("lat") or 0)
            lng_ins = float(data.get("lng") or 0)
        except (TypeError, ValueError):
            lat_ins, lng_ins = 0.0, 0.0
        if not (35.0 <= lat_ins <= 43.0 and 25.0 <= lng_ins <= 46.0):
            lat_ins, lng_ins = 0.0, 0.0
        cur = conn.execute(
            """
            INSERT INTO fsbo_leads (
                created_by, assigned_to, title, owner_name, phone, district, neighborhood, neighborhood_std,
                property_type, price, price_updated_at, gross_sqm, net_sqm, listing_url, portal, listing_date,
                sahibinden_city_id, sahibinden_town_id, sahibinden_neighborhood_id,
                lat, lng, building_age, in_site, builder_name, description,
                zoning_status, kaks_emsal, gabari, deed_status, ada_no, parsel_no,
                photo_url, photo_urls_json, external_id, specs_text, advertiser_name, seller_type,
                next_call_at, status, notes, reminded, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, 0, ?)
            """,
            (
                created_by,
                assigned_to,
                title_in or owner_display,
                owner_display,
                adv_phone,
                loc_in,
                nb_std,
                nb_std,
                inferred_ptype,
                int(data.get("price") or 0),
                now,
                int(data.get("gross_sqm") or 0),
                int(data.get("net_sqm") or 0),
                url,
                portal,
                listing_date_in,
                int(data.get("sahibinden_city_id") or 0),
                int(data.get("sahibinden_town_id") or 0),
                int(data.get("sahibinden_neighborhood_id") or 0),
                round(lat_ins, 6) if lat_ins else 0.0,
                round(lng_ins, 6) if lng_ins else 0.0,
                str(data.get("building_age") or "").strip()[:30],
                eff_in_site,
                eff_builder,
                desc_in,
                _clean_land_meta(data.get("zoning_status"), 80),
                _clean_land_meta(data.get("kaks_emsal"), 40),
                _clean_land_meta(data.get("gabari"), 40),
                _clean_land_meta(data.get("deed_status"), 60),
                _clean_land_meta(data.get("ada_no"), 30),
                _clean_land_meta(data.get("parsel_no"), 30),
                cover_url,
                urls_json,
                ext_id,
                specs_in,
                cleaned_adv,
                seller_type_in,
                initial_status,
                notes_ins,
                now,
            ),
        )
        new_id = int(cur.lastrowid)
        self._record_price_point_conn(conn, "fsbo", new_id, int(data.get("price") or 0), now)
        row = conn.execute("SELECT * FROM fsbo_leads WHERE id = ?", (new_id,)).fetchone()
        out_row = dict(row)
        return out_row, True

    def _post_refresh_fsbo_est(self, row: Dict[str, Any]) -> Dict[str, Any]:
        fid = int(row.get("id") or 0)
        if not fid or int(row.get("price") or 0) <= 0:
            return row
        try:
            from services.market_analytics import refresh_single_fsbo_valuation

            if refresh_single_fsbo_valuation(self, fid):
                with self.connect() as conn2:
                    r2 = conn2.execute("SELECT * FROM fsbo_leads WHERE id = ?", (fid,)).fetchone()
                    if r2:
                        return dict(r2)
        except Exception:
            pass
        return row

    @staticmethod
    def _row_detail_sig(row: Optional[Any]) -> Optional[tuple]:
        if not row:
            return None
        d = dict(row) if not isinstance(row, dict) else row
        return (
            d.get("title"),
            d.get("owner_name"),
            d.get("advertiser_name"),
            d.get("phone"),
            d.get("seller_type"),
            d.get("specs_text"),
            d.get("district"),
            d.get("photo_url"),
            d.get("photo_urls_json"),
            d.get("price"),
            d.get("gross_sqm"),
            d.get("net_sqm"),
            d.get("external_id"),
            d.get("listing_date"),
            d.get("status"),
            d.get("description") or "",
            d.get("lat") or 0.0,
            d.get("lng") or 0.0,
            d.get("builder_name") or "",
            d.get("in_site") or 0,
            d.get("zoning_status") or "",
            d.get("kaks_emsal") or "",
            d.get("gabari") or "",
            d.get("deed_status") or "",
            d.get("ada_no") or "",
            d.get("parsel_no") or "",
        )

    def _fsbo_detail_sig(self, url: str, ext_id: str) -> Optional[tuple]:
        with self.connect() as conn:
            return self._row_detail_sig(self._find_fsbo_by_url_or_ext(conn, url, ext_id))

    def upsert_fsbo_batch(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        added_items: List[Dict[str, Any]] = []
        updated_items: List[Dict[str, Any]] = []
        skipped = 0
        with self.connect() as conn:
            for item in items:
                u = str(item.get("url") or item.get("listing_url") or "").strip().split("?")[0].rstrip("/")
                eid = str(item.get("external_id") or "").strip()
                before_sig = self._row_detail_sig(self._find_fsbo_by_url_or_ext(conn, u, eid))
                row, created = self._upsert_fsbo_ingest_conn(conn, item, defer_est=True)
                if not row:
                    skipped += 1
                    continue
                row.pop("_changed_est_fields", None)
                if created:
                    added_items.append(row)
                    continue
                if before_sig != self._row_detail_sig(row):
                    updated_items.append(row)
                else:
                    skipped += 1

        affected_ids = [int(r["id"]) for r in (*added_items, *updated_items) if r.get("id")]
        if affected_ids:
            try:
                from services.market_analytics import refresh_fsbo_valuations_for_ids

                refresh_fsbo_valuations_for_ids(self, affected_ids)
            except Exception:
                pass

        return {"added_items": added_items, "updated_items": updated_items, "skipped": skipped}

    def check_fsbo_archive_status(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Arama sayfasındaki ilan numaralarının/URL'lerin FSBO arşivindeki detay durumunu döndürür."""
        results: List[Dict[str, Any]] = []
        today_iso = datetime.now().isoformat()[:10]
        slice_items = items[:120]
        ext_ids = sorted({str(it.get("external_id") or "").strip() for it in slice_items if str(it.get("external_id") or "").strip()})
        urls = sorted({str(it.get("url") or it.get("listing_url") or "").strip().split("?")[0].rstrip("/") for it in slice_items if str(it.get("url") or it.get("listing_url") or "").strip()})
        by_ext: Dict[str, sqlite3.Row] = {}
        by_url: Dict[str, sqlite3.Row] = {}
        with self.connect() as conn:
            if ext_ids:
                ph_e = ",".join("?" for _ in ext_ids)
                for r in conn.execute(f"SELECT * FROM fsbo_leads WHERE external_id IN ({ph_e}) ORDER BY id ASC", ext_ids).fetchall():
                    ek = str(r["external_id"] or "").strip()
                    if ek and ek not in by_ext:
                        by_ext[ek] = r
            if urls:
                ph_u = ",".join("?" for _ in urls)
                for r in conn.execute(f"SELECT * FROM fsbo_leads WHERE listing_url IN ({ph_u}) ORDER BY id ASC", urls).fetchall():
                    uk = str(r["listing_url"] or "").strip()
                    if uk and uk not in by_url:
                        by_url[uk] = r
            for item in slice_items:
                url = str(item.get("url") or item.get("listing_url") or "").strip().split("?")[0].rstrip("/")
                ext_id = str(item.get("external_id") or "").strip()
                row = by_ext.get(ext_id) if ext_id else None
                if row is None and url:
                    row = by_url.get(url)
                if row is None and ext_id and len(ext_id) >= 6:
                    row = self._find_fsbo_by_url_or_ext(conn, url, ext_id)
                if not row:
                    results.append(
                        {
                            "external_id": ext_id,
                            "url": url,
                            "state": "new",
                            "has_detail": False,
                            "missing_hint": "Yeni",
                            "price_updated_today": False,
                            "archived_price": 0,
                        }
                    )
                    continue
                d = dict(row)
                st = (d.get("status") or "yeni").lower()
                p_today = str(d.get("price_updated_at") or "")[:10] == today_iso
                a_price = int(d.get("price") or 0)
                if st == "yayinda_degil" or "yayinda degil" in tr_norm(d.get("seller_type") or ""):
                    results.append(
                        {
                            "id": d["id"],
                            "external_id": d.get("external_id") or ext_id,
                            "url": d.get("listing_url") or url,
                            "state": "inactive",
                            "has_detail": True,
                            "missing_hint": "Yayında Değil",
                            "price_updated_today": True,
                            "archived_price": a_price,
                        }
                    )
                    continue
                if st == "emlak_ofisi" or self.is_agency_item(d):
                    ag_miss = self.get_agency_missing_bits(d)
                    if ag_miss:
                        results.append(
                            {
                                "id": d["id"],
                                "external_id": d.get("external_id") or ext_id,
                                "url": d.get("listing_url") or url,
                                "state": "agency_needs_detail",
                                "has_detail": False,
                                "missing_hint": ", ".join(ag_miss),
                                "price_updated_today": p_today,
                                "archived_price": a_price,
                            }
                        )
                    else:
                        results.append(
                            {
                                "id": d["id"],
                                "external_id": d.get("external_id") or ext_id,
                                "url": d.get("listing_url") or url,
                                "state": "agency",
                                "has_detail": True,
                                "missing_hint": "Ofis Tam",
                                "price_updated_today": p_today,
                                "archived_price": a_price,
                            }
                        )
                    continue
                if st in ("olumsuz", "portfoye_donustu"):
                    results.append(
                        {
                            "id": d["id"],
                            "external_id": d.get("external_id") or ext_id,
                            "url": d.get("listing_url") or url,
                            "state": "closed",
                            "has_detail": True,
                            "missing_hint": st,
                            "price_updated_today": p_today,
                            "archived_price": a_price,
                        }
                    )
                    continue
                missing = get_fsbo_missing_bits(d)
                if missing:
                    results.append(
                        {
                            "id": d["id"],
                            "external_id": d.get("external_id") or ext_id,
                            "url": d.get("listing_url") or url,
                            "state": "needs_detail",
                            "has_detail": False,
                            "missing_hint": ", ".join(missing),
                            "price_updated_today": p_today,
                            "archived_price": a_price,
                        }
                    )
                else:
                    results.append(
                        {
                            "id": d["id"],
                            "external_id": d.get("external_id") or ext_id,
                            "url": d.get("listing_url") or url,
                            "state": "complete",
                            "has_detail": True,
                            "missing_hint": "",
                            "price_updated_today": p_today,
                            "archived_price": a_price,
                        }
                    )
        return results

    # Geriye dönük uyumluluk sarmalayıcıları — tüm veriler tek kaynak olarak fsbo_leads'te tutulur
    def upsert_review_listing(self, data: Dict[str, Any]) -> tuple[Dict[str, Any], bool]:
        return self.upsert_fsbo_ingest(data)

    def upsert_review_listings_batch(self, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self.upsert_fsbo_batch(items)

    def list_review_listings(self, status: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
        if status == "inceleniyor":
            return []
        return self.list_fsbo_leads(
            only_due=False,
            status=status,
            exclude_agency=(status != "emlak_ofisi"),
            limit=limit,
        )

    def get_review_listing(self, rev_id: int) -> Optional[Dict[str, Any]]:
        return self.get_fsbo_lead(rev_id)

    def update_review_listing_status(
        self, rev_id: int, status: str, assigned_to: Optional[int] = None
    ) -> None:
        status_map = {"inceleniyor": "yeni", "uygun_degil": "olumsuz", "arandi": "gorusuldu", "portfoy_oldu": "portfoye_donustu"}
        mapped = status_map.get(status, status)
        with self.connect() as conn:
            if assigned_to is not None:
                conn.execute(
                    "UPDATE fsbo_leads SET status = ?, assigned_to = ? WHERE id = ?",
                    (mapped, int(assigned_to), rev_id),
                )
            else:
                conn.execute("UPDATE fsbo_leads SET status = ? WHERE id = ?", (mapped, rev_id))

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
                "SELECT COUNT(*) FROM fsbo_leads WHERE status NOT IN ('portfoye_donustu', 'emlak_ofisi', 'olumsuz', 'yayinda_degil')"
            ).fetchone()[0]
        return {
            "active_properties": active_props,
            "total_properties": total_props,
            "active_requests": active_reqs,
            "seller_leads": seller_leads,
            "fsbo_open": fsbo_open,
        }
