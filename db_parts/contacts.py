from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional

from services.normalizer import tr_norm

_PLACEHOLDER_NAMES = {
    "",
    "ilan sahibi",
    "mulk sahibi",
    "sahibinden",
    "bilinmiyor",
    "incelenecek ilan",
    "fsbo ilani",
    "gizli",
}


def normalize_phone_key(raw: str) -> str:
    """Telefon numarasını tekil 10 haneli anahtara (ör. 5321234567) çevirir."""
    txt = str(raw or "").strip()
    if not txt or "gizli" in tr_norm(txt):
        return ""
    digits = re.sub(r"\D", "", txt)
    if len(digits) == 12 and digits.startswith("90"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    elif len(digits) > 10 and digits.startswith("0090"):
        digits = digits[4:]
    if len(digits) < 7:
        return ""
    return digits


def format_phone_display(raw: str, key: str = "") -> str:
    k = key or normalize_phone_key(raw)
    if len(k) == 10 and k.startswith("5"):
        return f"0{k[:3]} {k[3:6]} {k[6:8]} {k[8:10]}"
    if len(k) == 10:
        return f"0{k[:3]} {k[3:6]} {k[6:]}"
    return str(raw or "").strip() or k


class ContactsMixin:
    """Merkezi Ofis Telefon Rehberi, Çoklu İlan Eşleştirme ve Kara Liste (Do-Not-Call) katmanı."""

    @staticmethod
    def _clean_contact_name(name: str) -> str:
        n = str(name or "").strip()
        if not n or tr_norm(n) in _PLACEHOLDER_NAMES:
            return ""
        return n[:120]

    def _upsert_contact_conn(
        self,
        conn: sqlite3.Connection,
        phone: str,
        full_name: str = "",
        role_tag: str = "",
        notes: str = "",
        created_by: int = 0,
    ) -> Optional[Dict[str, Any]]:
        key = normalize_phone_key(phone)
        if not key:
            return None
        now = datetime.now().isoformat(timespec="seconds")
        disp = format_phone_display(phone, key)
        cname = self._clean_contact_name(full_name)
        rtag = (role_tag or "fsbo").strip().lower()
        note_clean = str(notes or "").strip()[:500]

        ex = conn.execute("SELECT * FROM contacts WHERE phone_norm = ?", (key,)).fetchone()
        if ex:
            ex_d = dict(ex)
            upd: Dict[str, Any] = {}
            if cname and (not ex_d.get("full_name") or tr_norm(ex_d.get("full_name") or "") in _PLACEHOLDER_NAMES):
                upd["full_name"] = cname
            elif cname and len(cname) > len(str(ex_d.get("full_name") or "")) and rtag in ("owner", "buyer", "manual"):
                upd["full_name"] = cname
            if disp and not ex_d.get("phone_display"):
                upd["phone_display"] = disp
            cur_tag = (ex_d.get("role_tag") or "").strip().lower()
            if rtag and cur_tag in ("", "fsbo") and rtag != cur_tag:
                upd["role_tag"] = rtag
            if note_clean:
                cur_notes = str(ex_d.get("notes") or "").strip()
                if note_clean not in cur_notes:
                    upd["notes"] = f"{cur_notes}\n{note_clean}".strip()[:1000]
            if upd:
                upd["updated_at"] = now
                set_sql = ", ".join(f"{k} = ?" for k in upd)
                conn.execute(
                    f"UPDATE contacts SET {set_sql} WHERE phone_norm = ?",
                    [*upd.values(), key],
                )
            row = conn.execute("SELECT * FROM contacts WHERE phone_norm = ?", (key,)).fetchone()
            return dict(row) if row else None

        conn.execute(
            """
            INSERT INTO contacts (
                phone_norm, phone_display, full_name, role_tag,
                is_blacklisted, blacklist_reason, notes, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, 0, '', ?, ?, ?, ?)
            """,
            (key, disp, cname, rtag or "fsbo", note_clean, int(created_by or 0), now, now),
        )
        row = conn.execute("SELECT * FROM contacts WHERE phone_norm = ?", (key,)).fetchone()
        return dict(row) if row else None

    def upsert_contact(
        self,
        phone: str,
        full_name: str = "",
        role_tag: str = "other",
        notes: str = "",
        created_by: int = 0,
    ) -> Optional[Dict[str, Any]]:
        with self.connect() as conn:
            return self._upsert_contact_conn(
                conn,
                phone=phone,
                full_name=full_name,
                role_tag=role_tag,
                notes=notes,
                created_by=created_by,
            )

    def is_phone_blacklisted(self, phone: str) -> Optional[Dict[str, Any]]:
        key = normalize_phone_key(phone)
        if not key:
            return None
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM contacts WHERE phone_norm = ? AND is_blacklisted = 1 LIMIT 1",
                (key,),
            ).fetchone()
            return dict(row) if row else None

    def set_contact_blacklist(
        self,
        phone: str,
        blacklisted: bool = True,
        reason: str = "",
        user_id: int = 0,
        full_name: str = "",
    ) -> Optional[Dict[str, Any]]:
        key = normalize_phone_key(phone)
        if not key:
            return None
        now = datetime.now().isoformat(timespec="seconds")
        reason_clean = str(reason or "").strip()[:300]
        with self.connect() as conn:
            self._upsert_contact_conn(
                conn,
                phone=phone,
                full_name=full_name,
                role_tag="fsbo",
                created_by=user_id,
            )
            conn.execute(
                """
                UPDATE contacts
                SET is_blacklisted = ?, blacklist_reason = ?, updated_at = ?
                WHERE phone_norm = ?
                """,
                (1 if blacklisted else 0, reason_clean if blacklisted else "", now, key),
            )
            # Kara listeye alınınca bu numaraya ait açık FSBO kayıtlarını otomatik kapat
            if blacklisted:
                rows = conn.execute(
                    "SELECT id, phone, notes, status FROM fsbo_leads WHERE COALESCE(phone, '') != '' AND status NOT IN ('olumsuz', 'portfoye_donustu', 'yayinda_degil', 'emlak_ofisi')"
                ).fetchall()
                tag = f"🚫 Kara Liste{(': ' + reason_clean) if reason_clean else ''}"
                for r in rows:
                    if normalize_phone_key(r["phone"] or "") == key:
                        cur_n = str(r["notes"] or "")
                        new_n = f"{cur_n}\n{tag}".strip() if tag not in cur_n else cur_n
                        conn.execute(
                            "UPDATE fsbo_leads SET status = 'olumsuz', next_call_at = '', notes = ? WHERE id = ?",
                            (new_n, r["id"]),
                        )
            row = conn.execute("SELECT * FROM contacts WHERE phone_norm = ?", (key,)).fetchone()
            return dict(row) if row else None

    def get_phone_listing_counts(self, phones: List[str]) -> Dict[str, Dict[str, Any]]:
        """Bir grup telefon numarası için toplam FSBO/Ofis ilan sayısı ve kara liste/olumsuz geçmişini toplu döner."""
        wanted = {normalize_phone_key(p) for p in phones if normalize_phone_key(p)}
        if not wanted:
            return {}
        out: Dict[str, Dict[str, Any]] = {
            k: {"count": 0, "prev_olumsuz": 0, "blacklisted": False, "blacklist_reason": ""}
            for k in wanted
        }
        with self.connect() as conn:
            for r in conn.execute("SELECT phone, status FROM fsbo_leads WHERE COALESCE(phone, '') != ''").fetchall():
                k = normalize_phone_key(r["phone"] or "")
                if k in out:
                    out[k]["count"] += 1
                    if (r["status"] or "") == "olumsuz":
                        out[k]["prev_olumsuz"] += 1
            for r in conn.execute(
                "SELECT phone_norm, is_blacklisted, blacklist_reason FROM contacts WHERE is_blacklisted = 1"
            ).fetchall():
                k = r["phone_norm"]
                if k in out:
                    out[k]["blacklisted"] = True
                    out[k]["blacklist_reason"] = r["blacklist_reason"] or ""
        return out

    def sync_contacts_from_tables(self) -> int:
        """Mevcut fsbo_leads, properties, client_requests ve seller_leads tablolarındaki numaraları rehbere senkronize eder."""
        synced = 0
        with self.connect() as conn:
            for r in conn.execute(
                "SELECT phone, advertiser_name, owner_name, seller_type, status FROM fsbo_leads WHERE COALESCE(phone, '') != ''"
            ).fetchall():
                name = (r["advertiser_name"] or r["owner_name"] or "").strip()
                st = (r["status"] or "").lower()
                rtag = "agency" if st == "emlak_ofisi" else "fsbo"
                if self._upsert_contact_conn(conn, r["phone"], full_name=name, role_tag=rtag):
                    synced += 1
            for r in conn.execute(
                "SELECT owner_phone, owner_name, created_by FROM properties WHERE COALESCE(owner_phone, '') != ''"
            ).fetchall():
                if self._upsert_contact_conn(
                    conn, r["owner_phone"], full_name=r["owner_name"] or "", role_tag="owner", created_by=int(r["created_by"] or 0)
                ):
                    synced += 1
            for r in conn.execute(
                "SELECT phone, client_name, telegram_user_id FROM client_requests WHERE COALESCE(phone, '') != ''"
            ).fetchall():
                if self._upsert_contact_conn(
                    conn, r["phone"], full_name=r["client_name"] or "", role_tag="buyer", created_by=int(r["telegram_user_id"] or 0)
                ):
                    synced += 1
            for r in conn.execute(
                "SELECT phone, name FROM seller_leads WHERE COALESCE(phone, '') != ''"
            ).fetchall():
                if self._upsert_contact_conn(conn, r["phone"], full_name=r["name"] or "", role_tag="seller"):
                    synced += 1
        return synced

    def get_contact_detail_by_phone(self, phone: str, user_id: int = 0) -> Dict[str, Any]:
        """Bir telefon numarasına bağlı tüm FSBO ilanları, portföyler ve müşteri taleplerini döner."""
        key = normalize_phone_key(phone)
        if not key:
            return {"ok": False, "error": "invalid_phone"}
        is_adm = (not user_id) or self.is_admin(user_id)
        claimed_others = [] if is_adm else self.get_other_agents_regions(user_id)

        with self.connect() as conn:
            c_row = conn.execute("SELECT * FROM contacts WHERE phone_norm = ?", (key,)).fetchone()
            contact = dict(c_row) if c_row else {
                "phone_norm": key,
                "phone_display": format_phone_display(phone, key),
                "full_name": "",
                "role_tag": "fsbo",
                "is_blacklisted": 0,
                "blacklist_reason": "",
                "notes": "",
            }

            fsbo_items: List[Dict[str, Any]] = []
            for r in conn.execute(
                "SELECT id, title, district, neighborhood_std, price, gross_sqm, net_sqm, status, seller_type, listing_date, created_at, notes, phone FROM fsbo_leads WHERE COALESCE(phone, '') != '' ORDER BY id DESC"
            ).fetchall():
                if normalize_phone_key(r["phone"] or "") != key:
                    continue
                d = dict(r)
                d.pop("phone", None)
                d["territory_locked"] = bool(
                    not is_adm and claimed_others and self._matches_any_region(str(d.get("district") or ""), claimed_others)
                )
                fsbo_items.append(d)

            prop_items: List[Dict[str, Any]] = []
            for r in conn.execute(
                "SELECT id, code, title, district, neighborhood, price, status, owner_phone FROM properties WHERE COALESCE(owner_phone, '') != '' ORDER BY id DESC"
            ).fetchall():
                if normalize_phone_key(r["owner_phone"] or "") != key:
                    continue
                d = dict(r)
                d.pop("owner_phone", None)
                prop_items.append(d)

            req_items: List[Dict[str, Any]] = []
            for r in conn.execute(
                "SELECT id, client_name, district, property_type, max_price, active, phone FROM client_requests WHERE COALESCE(phone, '') != '' ORDER BY id DESC"
            ).fetchall():
                if normalize_phone_key(r["phone"] or "") != key:
                    continue
                d = dict(r)
                d.pop("phone", None)
                req_items.append(d)

        # Bölge koruması: normal danışman yalnızca başka danışmanın bölgesindeki FSBO'ya ait telefonsa numarayı gizler
        only_other_territory = (
            not is_adm
            and not contact.get("is_blacklisted")
            and not prop_items
            and not req_items
            and bool(fsbo_items)
            and all(it.get("territory_locked") for it in fsbo_items)
        )
        if only_other_territory:
            contact["phone_display"] = "🔒 Bölge Korumalı"
            contact["phone_masked"] = True

        return {
            "ok": True,
            "contact": contact,
            "fsbo_items": fsbo_items,
            "prop_items": prop_items,
            "req_items": req_items,
        }

    def list_contacts(
        self,
        q: str = "",
        role_filter: str = "",
        only_blacklisted: bool = False,
        only_multi: bool = False,
        user_id: int = 0,
        limit: int = 60,
    ) -> Dict[str, Any]:
        """Rehberi ilan/portföy/talep sayılarıyla birlikte döner (son 4 hane veya isim araması destekler)."""
        is_adm = (not user_id) or self.is_admin(user_id)
        claimed_others = [] if is_adm else self.get_other_agents_regions(user_id)

        def _is_agency_row(row_d: Dict[str, Any]) -> bool:
            if (row_d.get("status") or "").lower() == "emlak_ofisi":
                return True
            stype = tr_norm(row_d.get("seller_type") or "")
            return any(
                kw in stype
                for kw in ("emlak", "ofis", "firma", "magaza", "banka", "insaat", "muteahhit", "turizm")
            )

        with self.connect() as conn:
            contacts_rows = [dict(r) for r in conn.execute("SELECT * FROM contacts ORDER BY is_blacklisted DESC, updated_at DESC").fetchall()]

            fsbo_all_by_key: Dict[str, List[Dict[str, Any]]] = {}
            fsbo_real_by_key: Dict[str, List[Dict[str, Any]]] = {}
            agency_by_key: Dict[str, List[Dict[str, Any]]] = {}
            for r in conn.execute(
                "SELECT id, title, district, price, status, seller_type, phone FROM fsbo_leads WHERE COALESCE(phone, '') != '' ORDER BY id DESC"
            ).fetchall():
                k = normalize_phone_key(r["phone"] or "")
                if not k:
                    continue
                rd = dict(r)
                fsbo_all_by_key.setdefault(k, []).append(rd)
                if _is_agency_row(rd):
                    agency_by_key.setdefault(k, []).append(rd)
                else:
                    fsbo_real_by_key.setdefault(k, []).append(rd)

            prop_by_key: Dict[str, int] = {}
            for r in conn.execute("SELECT owner_phone FROM properties WHERE COALESCE(owner_phone, '') != ''").fetchall():
                k = normalize_phone_key(r["owner_phone"] or "")
                if k:
                    prop_by_key[k] = prop_by_key.get(k, 0) + 1

            req_by_key: Dict[str, int] = {}
            for r in conn.execute("SELECT phone FROM client_requests WHERE COALESCE(phone, '') != ''").fetchall():
                k = normalize_phone_key(r["phone"] or "")
                if k:
                    req_by_key[k] = req_by_key.get(k, 0) + 1

        qn = tr_norm(q)
        q_digits = re.sub(r"\D", "", q or "")
        rf = (role_filter or "").strip().lower()

        items_out: List[Dict[str, Any]] = []
        total_bl = 0
        total_multi = 0

        for c in contacts_rows:
            k = c["phone_norm"]
            fs_all = fsbo_all_by_key.get(k, [])
            fs_real = fsbo_real_by_key.get(k, [])
            ag_list = agency_by_key.get(k, [])
            p_cnt = prop_by_key.get(k, 0)
            r_cnt = req_by_key.get(k, 0)
            f_cnt = len(fs_real)
            a_cnt = len(ag_list)
            total_links = f_cnt + a_cnt + p_cnt + r_cnt

            if c.get("is_blacklisted"):
                total_bl += 1
            if f_cnt >= 2:
                total_multi += 1

            # Bölge koruması: başka danışmanın bölgesine ait tekil FSBO kişisinin numarasını gizle
            masked = False
            if not is_adm and not c.get("is_blacklisted") and p_cnt == 0 and r_cnt == 0 and fs_all and claimed_others:
                if all(self._matches_any_region(str(x.get("district") or ""), claimed_others) for x in fs_all):
                    masked = True

            if only_blacklisted and not c.get("is_blacklisted"):
                continue
            if only_multi and f_cnt < 2:
                continue
            c_role = (c.get("role_tag") or "").strip().lower()
            if rf and rf not in ("all", "tumu"):
                if rf == "owner" and p_cnt == 0 and c_role != "owner":
                    continue
                elif rf == "buyer" and r_cnt == 0 and c_role != "buyer":
                    continue
                elif rf == "fsbo" and (f_cnt == 0 and (c_role != "fsbo" or a_cnt > 0)):
                    continue
                elif rf == "agency" and a_cnt == 0 and c_role not in ("agency", "builder"):
                    continue
                elif rf not in ("owner", "buyer", "fsbo", "agency") and c_role != rf:
                    continue

            if qn:
                hay = tr_norm(f"{c.get('full_name') or ''} {c.get('notes') or ''} {c.get('blacklist_reason') or ''}")
                phone_match = bool(q_digits) and (not masked) and (q_digits in k)
                if qn not in hay and not phone_match:
                    continue

            sample_nbs = sorted({str(x.get("district") or "").split("/")[-1].strip() for x in fs_all if x.get("district")})[:3]
            items_out.append(
                {
                    "id": c["id"],
                    "phone_norm": "" if masked else k,
                    "phone_display": "🔒 Bölge Korumalı" if masked else (c.get("phone_display") or format_phone_display(k, k)),
                    "phone_masked": masked,
                    "full_name": c.get("full_name") or "",
                    "role_tag": c.get("role_tag") or "fsbo",
                    "is_blacklisted": bool(c.get("is_blacklisted")),
                    "blacklist_reason": c.get("blacklist_reason") or "",
                    "notes": c.get("notes") or "",
                    "fsbo_count": f_cnt,
                    "agency_count": a_cnt,
                    "prop_count": p_cnt,
                    "req_count": r_cnt,
                    "total_links": total_links,
                    "sample_regions": sample_nbs,
                    "updated_at": (c.get("updated_at") or "")[:16],
                }
            )

        if only_multi:
            items_out.sort(key=lambda x: (-x["fsbo_count"], -int(x["is_blacklisted"]), x["full_name"]))

        return {
            "ok": True,
            "items": items_out[: max(1, min(200, int(limit or 60)))],
            "total": len(items_out),
            "summary": {
                "total_contacts": len(contacts_rows),
                "blacklisted": total_bl,
                "multi_listing": total_multi,
            },
        }
