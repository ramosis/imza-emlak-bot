from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from database import Database
from services.ingest_server import _item_matches_fsbo_filters
from services.locations import _tr_norm, normalize_neighborhood, parse_location_text
from services.neighborhood_graph import NeighborhoodGraph, fsbo_opportunity


class NeighborhoodGraphAndLocationTests(unittest.TestCase):
    def test_aliases_and_location_parsing(self) -> None:
        self.assertEqual(normalize_neighborhood("İnköyü"), "İnköy")
        self.assertEqual(normalize_neighborhood("Organizesanayi"), "Organize Sanayi")
        self.assertEqual(normalize_neighborhood("OSB"), "Organize Sanayi")
        self.assertEqual(normalize_neighborhood("100. Yıl Mh."), "100. Yıl")
        self.assertEqual(normalize_neighborhood("Bölcek"), "Bölücek")
        self.assertEqual(normalize_neighborhood("Gaybiefendi"), "Gaybiefendi")
        self.assertEqual(_tr_norm("KİRALIK İŞYERİ"), "kiralik isyeri")
        parsed = parse_location_text("Kütahya / Merkez / Alipaşa Mah.")
        self.assertEqual(parsed, {"city": "Kütahya", "district": "Merkez", "neighborhood": "Alipaşa"})

    def test_zafertepe_spillover_and_fsbo_ranking(self) -> None:
        g = NeighborhoodGraph()
        spill = dict(g.demand_spillover("Zafertepe", threshold=0.65))
        self.assertIn("Bölücek", spill)
        self.assertGreaterEqual(spill["Bölücek"], 0.85)

        b_opp = fsbo_opportunity("Zafertepe", "Bölücek", graph=g)["score"]
        a_opp = fsbo_opportunity("Zafertepe", "Akkent", graph=g)["score"]
        e_opp = fsbo_opportunity("Zafertepe", "Evliya Çelebi", graph=g)["score"]
        c_opp = fsbo_opportunity("Zafertepe", "Çalca", graph=g)["score"]
        self.assertGreater(b_opp, e_opp)
        self.assertGreater(a_opp, e_opp)
        self.assertGreater(e_opp, c_opp)

    def test_recommend_excludes_own_and_claimed(self) -> None:
        g = NeighborhoodGraph()
        recs = g.recommend_fsbo_targets(["Zafertepe"], claimed_by_others=["Akkent"])
        targets = [r["target"] for r in recs]
        self.assertNotIn("Zafertepe", targets)
        self.assertNotIn("Akkent", targets)
        self.assertEqual(targets[0], "Bölücek")

    def test_db_two_layer_location_and_review_ids(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Database(Path(td) / "loc.db")
            res_city = d.resolve_location_two_layer("Merkez / İnköyü", city_id=43)
            self.assertEqual(res_city["city"], "Kütahya")
            row, created = d.upsert_review_listing(
                {
                    "url": "https://www.sahibinden.com/ilan/test-43/detay",
                    "external_id": "1234567",
                    "title": "Test Satılık Villa Bölcek",
                    "gross_sqm": 180,
                    "net_sqm": 150,
                    "location_text": "Kütahya / Merkez / Bölcek",
                    "sahibinden_city_id": 43,
                    "sahibinden_town_id": 10,
                    "sahibinden_neighborhood_id": 99,
                }
            )
            self.assertTrue(created)
            self.assertEqual(row["sahibinden_city_id"], 43)
            self.assertEqual(row["gross_sqm"], 180)
            self.assertEqual(row["net_sqm"], 150)

    def test_review_detail_syncs_existing_fsbo_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # İlk gönderim doğrudan fsbo_leads'e yeni (incelenmemiş) olarak girmeli; ikon URL'leri elenmeli
            d2 = Database(Path(td) / "sync.db")
            url = "https://www.sahibinden.com/ilan/emlak-konut-satilik-987654321/detay"
            res0 = d2.upsert_fsbo_batch(
                [
                    {
                        "url": url,
                        "external_id": "987654321",
                        "title": "Zafertepe Satılık 3+1 Daire",
                        "price": 3200000,
                        "gross_sqm": 145,
                        "location_text": "Kütahya / Merkez / Zafertepe",
                        "photo_url": "https://s0.shbdn.com/assets/images/iconHasMegaPhotoLarge:abc.png",
                        "photo_urls": ["https://s0.shbdn.com/assets/images/iconHasMegaPhotoLarge:abc.png"],
                    }
                ]
            )
            self.assertEqual(len(res0["added_items"]), 1)
            fsbo = res0["added_items"][0]
            self.assertEqual(fsbo["status"], "yeni")
            self.assertEqual(fsbo["phone"], "")
            self.assertEqual(fsbo["photo_url"], "")
            self.assertEqual(fsbo["photo_urls_json"], "[]")

            # Detay + telefon + çoklu fotoğraf sonradan geldiğinde doğrudan aynı FSBO kaydını güncellemeli
            res = d2.upsert_fsbo_batch(
                [
                    {
                        "url": url,
                        "external_id": "987654321",
                        "title": "Zafertepe Satılık 3+1 Daire",
                        "price": 3150000,
                        "gross_sqm": 145,
                        "net_sqm": 125,
                        "specs_text": "3+1 | Brüt: 145 m² | Net: 125 m²",
                        "advertiser_name": "Mehmet Bey",
                        "advertiser_phone": "0555 123 45 67",
                        "seller_type": "Sahibinden",
                        "photo_urls": [
                            "https://i0.shbdn.com/photos/1/thmb_a.jpg",
                            "https://i0.shbdn.com/photos/2/x5_b.jpg",
                        ],
                    }
                ]
            )
            self.assertEqual(len(res["updated_items"]), 1)
            self.assertEqual(res["skipped"], 0)
            updated_fsbo = d2.get_fsbo_lead(fsbo["id"])
            self.assertEqual(updated_fsbo["phone"], "0555 123 45 67")
            self.assertEqual(updated_fsbo["owner_name"], "Mehmet Bey")
            self.assertEqual(updated_fsbo["title"], "Zafertepe Satılık 3+1 Daire")
            self.assertEqual(updated_fsbo["gross_sqm"], 145)
            self.assertEqual(updated_fsbo["net_sqm"], 125)
            self.assertEqual(updated_fsbo["price"], 3150000)
            self.assertEqual(updated_fsbo["external_id"], "987654321")
            self.assertIn("https://i0.shbdn.com/photos/1/x5_a.jpg", updated_fsbo["photo_urls_json"])
            self.assertIn("https://i0.shbdn.com/photos/2/x5_b.jpg", updated_fsbo["photo_urls_json"])

            # Oda + fiyat filtresi testleri
            item_31 = {"title": "Merkez Daire", "specs_text": "3+1 | Brüt: 145 m²", "price": 3150000}
            item_21 = {"title": "Satılık 2+1 Fırsat", "specs_text": "", "price": 2400000}
            self.assertTrue(_item_matches_fsbo_filters(item_31, rooms_filter="3+1", min_price=3000000, max_price=4000000))
            self.assertFalse(_item_matches_fsbo_filters(item_21, rooms_filter="3+1", min_price=0, max_price=0))
            self.assertFalse(_item_matches_fsbo_filters(item_31, rooms_filter="", min_price=0, max_price=3000000))
            self.assertTrue(_item_matches_fsbo_filters({"title": "Stüdyo Daire", "specs_text": "", "price": 1200000}, rooms_filter="1+0"))

    def test_own_office_prefix_cleanup_and_rescue(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Database(Path(td) / "clean.db")
            row_ind, created = d.upsert_review_listing(
                {
                    "url": "https://www.sahibinden.com/ilan/test-sahibinden-1321357381/detay",
                    "external_id": "1321357381",
                    "title": "Meydan kiralık daire",
                    "advertiser_name": "İMZA GAYRİMENKUL YATIRIM OFİSİ — Muhammed S.",
                    "seller_type": "Sahibinden",
                }
            )
            self.assertTrue(created)
            self.assertEqual(row_ind["advertiser_name"], "Muhammed S.")
            self.assertEqual(row_ind["status"], "yeni")

            # Arama listesinden yanlış emlak_ofisi işaretlenmiş ilan, detaydan Sahibinden gelince kurtarılmalı
            row_ag, _ = d.upsert_review_listing(
                {
                    "url": "https://www.sahibinden.com/ilan/test-search-flag-1354245678/detay",
                    "external_id": "1354245678",
                    "title": "SAHİBİNDEN 2+1",
                    "seller_type": "Emlak Ofisi / Firma",
                }
            )
            self.assertEqual(row_ag["status"], "emlak_ofisi")
            rescued, _ = d.upsert_review_listing(
                {
                    "url": "https://www.sahibinden.com/ilan/test-search-flag-1354245678/detay",
                    "external_id": "1354245678",
                    "title": "SAHİBİNDEN 2+1",
                    "advertiser_name": "Ali V.",
                    "advertiser_phone": "0555 999 88 77",
                    "seller_type": "Sahibinden",
                }
            )
            self.assertEqual(rescued["status"], "yeni")
            self.assertEqual(rescued["advertiser_name"], "Ali V.")

            # Rakip emlak ofisi normal şekilde emlak_ofisi kalmalı
            row_comp, _ = d.upsert_review_listing(
                {
                    "url": "https://www.sahibinden.com/ilan/test-rakip-999111222/detay",
                    "external_id": "999111222",
                    "title": "Rakip Ofis Daire",
                    "advertiser_name": "ABC Emlak — Hasan K.",
                    "seller_type": "Emlak Ofisi / Firma",
                }
            )
            self.assertEqual(row_comp["status"], "emlak_ofisi")
            self.assertEqual(row_comp["advertiser_name"], "ABC Emlak — Hasan K.")

    def test_review_migration_to_fsbo_and_photo_sanitization(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "mig.db"
            conn = sqlite3.connect(str(db_path))
            conn.executescript(
                """
                CREATE TABLE review_listings (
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
                    status TEXT DEFAULT 'yeni',
                    assigned_to INTEGER DEFAULT 0,
                    added_by INTEGER DEFAULT 0,
                    notes TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                INSERT INTO review_listings (url, external_id, title, price, location_text, photo_url, photo_urls_json, status, created_at)
                VALUES
                  ('https://www.sahibinden.com/ilan/emlak-konut-satilik-111222333/detay', '111222333', 'Satılık 3+1 Sporkent', 3500000, 'Kütahya / Merkez / Dumlupınar',
                   'https://s0.shbdn.com/assets/images/iconHasMegaPhotoLarge:123.png',
                   '["https://s0.shbdn.com/assets/images/iconHasMegaPhotoLarge:123.png"]', 'yeni', '2026-12-25T10:00:00'),
                  ('https://www.sahibinden.com/ilan/emlak-konut-kiralik-444555666/detay', '444555666', 'Ofis Kiralık Daire', 18000, 'Kütahya / Merkez / Meydan',
                   'https://i0.shbdn.com/photos/44/lthmb_test.jpg',
                   '["https://i0.shbdn.com/photos/44/lthmb_test.jpg"]', 'emlak_ofisi', '2026-12-25T10:01:00');
                """
            )
            conn.commit()
            conn.close()

            d = Database(db_path)
            yeni_rows = d.list_fsbo_leads(status="yeni", exclude_agency=True, limit=50)
            agency_rows = d.list_fsbo_leads(status="emlak_ofisi", exclude_agency=False, limit=50)
            self.assertEqual(len(yeni_rows), 1)
            self.assertEqual(yeni_rows[0]["title"], "Satılık 3+1 Sporkent")
            self.assertEqual(yeni_rows[0]["photo_url"], "")
            self.assertEqual(yeni_rows[0]["photo_urls_json"], "[]")
            self.assertEqual(len(agency_rows), 1)
            self.assertEqual(agency_rows[0]["photo_url"], "https://i0.shbdn.com/photos/44/x5_test.jpg")

            # İkinci başlatmada mükerrer satır üretilmemeli
            d2 = Database(db_path)
            self.assertEqual(len(d2.list_fsbo_leads(status="yeni", exclude_agency=True, limit=50)), 1)
            self.assertEqual(len(d2.list_fsbo_leads(status="emlak_ofisi", exclude_agency=False, limit=50)), 1)

            # Yeniden Ara sorgusu yalnızca aranmış/hatırlatmalı kayıtları dönmeli, 'yeni' dönmemeli
            recall_before = d2.list_fsbo_leads_by_statuses(["ulasilamadi", "tekrar_ara", "gorusuldu", "randevu"])
            self.assertEqual(recall_before, [])
            d2.update_fsbo_lead_action(yeni_rows[0]["id"], "tekrar_ara", "2026-12-28T10:00:00")
            recall_after = d2.list_fsbo_leads_by_statuses(["ulasilamadi", "tekrar_ara", "gorusuldu", "randevu"])
            self.assertEqual(len(recall_after), 1)
            self.assertEqual(d2.list_fsbo_leads(status="yeni", exclude_agency=True, limit=50), [])

            # Arşiv durum kontrolü (eksik vs ofis vs yeni vs detay tamam)
            d2.upsert_fsbo_ingest(
                {
                    "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-777888999/detay",
                    "external_id": "777888999",
                    "title": "Tam Detay Daire",
                    "advertiser_name": "Kemal B.",
                    "advertiser_phone": "0555 000 11 22",
                    "seller_type": "Sahibinden",
                    "net_sqm": 115,
                    "description": "Merkezi konumda masrafsız 3+1 daire.",
                    "photo_urls": ["https://i0.shbdn.com/photos/77/x5_ok.jpg"],
                }
            )
            chk = d2.check_fsbo_archive_status(
                [
                    {"external_id": "111222333", "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-111222333/detay"},
                    {"external_id": "444555666", "url": "https://www.sahibinden.com/ilan/emlak-konut-kiralik-444555666/detay"},
                    {"external_id": "777888999", "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-777888999/detay"},
                    {"external_id": "999000111", "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-999000111/detay"},
                ]
            )
            self.assertEqual([r["state"] for r in chk], ["needs_detail", "agency_needs_detail", "complete", "new"])
            self.assertTrue(chk[2]["has_detail"])
            self.assertFalse(chk[0]["has_detail"])

            # Yayından kalkan (telefonsuz) ilan yayinda_degil olur ve tekrar açılmaması için inactive döner
            d2.upsert_fsbo_batch(
                [
                    {
                        "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-111222333/detay",
                        "external_id": "111222333",
                        "is_inactive": True,
                        "seller_type": "Yayında Değil",
                    },
                    {
                        "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-777888999/detay",
                        "external_id": "777888999",
                        "is_inactive": True,
                        "seller_type": "Yayında Değil",
                    },
                    {
                        "url": "https://www.sahibinden.com/ilan/yok-olmus-bilinmeyen-888000111/detay",
                        "external_id": "888000111",
                        "is_inactive": True,
                        "seller_type": "Yayında Değil",
                    },
                ]
            )
            dead_no_phone = d2.get_fsbo_lead(yeni_rows[0]["id"])
            self.assertEqual(dead_no_phone["status"], "yayinda_degil")
            self.assertEqual(dead_no_phone["title"], "Satılık 3+1 Sporkent")
            dead_with_phone = d2.check_fsbo_archive_status(
                [
                    {"external_id": "111222333", "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-111222333/detay"},
                    {"external_id": "777888999", "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-777888999/detay"},
                    {"external_id": "888000111", "url": "https://www.sahibinden.com/ilan/yok-olmus-bilinmeyen-888000111/detay"},
                ]
            )
            self.assertEqual([r["state"] for r in dead_with_phone], ["inactive", "inactive", "new"])
            callable_row = d2.get_fsbo_lead(dead_with_phone[1]["id"])
            self.assertEqual(callable_row["status"], "yeni")
            self.assertEqual(callable_row["phone"], "0555 000 11 22")
            self.assertEqual(callable_row["seller_type"], "Yayında Değil")
            self.assertIn(callable_row["id"], [x["id"] for x in d2.list_fsbo_leads(status="yeni")])
            self.assertNotIn(dead_no_phone["id"], [x["id"] for x in d2.list_fsbo_leads(exclude_agency=True)])

    def test_unlimited_fsbo_and_swipe_pagination_http(self) -> None:
        import asyncio
        import json
        import urllib.request
        from unittest.mock import patch

        import services.ingest_server as ing_mod
        import db_parts.requests_agents as ra_mod

        with tempfile.TemporaryDirectory() as td:
            d = Database(Path(td) / "deck.db")
            uid = 900123
            d.upsert_agent_request(uid, "Test Berater", "05551112233")
            d.set_agent_status(uid, "approved")
            d.set_agent_lang(uid, "de")

            batch = [
                {
                    "url": f"https://www.sahibinden.com/ilan/emlak-konut-satilik-{700000000 + i}/detay",
                    "external_id": str(700000000 + i),
                    "title": f"Alipaşa Satılık Daire #{i}",
                    "price": 2500000 + i * 10000,
                    "location_text": "Kütahya / Merkez / Alipaşa",
                    "seller_type": "Sahibinden",
                }
                for i in range(35)
            ]
            d.upsert_fsbo_batch(batch)
            all_yeni = d.list_fsbo_leads(status="yeni", exclude_agency=True, limit=0)
            self.assertEqual(len(all_yeni), 35)

            req_item = d.add_client_request(
                {
                    "client_name": "Ali Demir",
                    "listing_type": "satilik",
                    "property_type": "Daire",
                    "district": "Merkez",
                    "max_price": 2600000,
                }
            )
            pool = d.list_client_requests(limit=500)
            hits = d.match_fsbo_with_requests(
                {"district": "Kütahya / Merkez / Alipaşa", "price": 2500000, "title": "Satılık Daire"},
                requests_pool=pool,
            )
            self.assertEqual([h["id"] for h in hits], [req_item["id"]])

            loop = asyncio.new_event_loop()
            server = None
            try:
                with (
                    patch.object(ing_mod, "db", d),
                    patch.object(ra_mod, "db", d, create=True),
                    patch.object(ing_mod.settings, "ingest_port", 0),
                    patch.object(ing_mod.settings, "ingest_api_key", "secret-test-key"),
                ):
                    server = ing_mod.start_ingest_server(None, loop)
                    port = server.server_address[1]
                    req1 = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/swipe-cards?uid={uid}&tab=cards&limit=25",
                        headers={"X-Api-Key": "secret-test-key"},
                    )
                    with urllib.request.urlopen(req1, timeout=5) as resp1:
                        p1 = json.loads(resp1.read().decode("utf-8"))
                    self.assertTrue(p1["ok"])
                    self.assertEqual(p1["total"], 35)
                    self.assertEqual(len(p1["items"]), 25)
                    self.assertTrue(p1["has_more"])
                    self.assertEqual(p1["lang"], "de")
                    self.assertEqual(p1["items"][0]["status_label"], "🆕 Ungeprüft")
                    self.assertEqual(p1["items"][0]["title"], "Alipaşa Satılık Daire #34")

                    excl = ",".join(str(x["id"]) for x in p1["items"])
                    req2 = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/swipe-cards?uid={uid}&tab=cards&limit=25&exclude_ids={excl}",
                        headers={"X-Api-Key": "secret-test-key"},
                    )
                    with urllib.request.urlopen(req2, timeout=5) as resp2:
                        p2 = json.loads(resp2.read().decode("utf-8"))
                    self.assertEqual(p2["total"], 35)
                    self.assertEqual(len(p2["items"]), 10)
                    self.assertFalse(p2["has_more"])
                    ids1 = {x["id"] for x in p1["items"]}
                    ids2 = {x["id"] for x in p2["items"]}
                    self.assertEqual(len(ids1 & ids2), 0)
                    self.assertEqual(len(ids1 | ids2), 35)

                    req3 = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/office-overview?uid={uid}",
                        headers={"X-Api-Key": "secret-test-key"},
                    )
                    with urllib.request.urlopen(req3, timeout=5) as resp3:
                        ov = json.loads(resp3.read().decode("utf-8"))
                    self.assertEqual(ov["lang"], "de")
            finally:
                if server is not None:
                    server.shutdown()
                    server.server_close()
                loop.close()

    def test_agent_lang_ui_and_content_preservation(self) -> None:
        import re
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup
        from services.formatting import format_property_card
        from services.fsbo_scripts import fsbo_status_label
        from services.i18n import localize_kb, matches_reply_btn, reply_btn_regex

        with tempfile.TemporaryDirectory() as td:
            d = Database(Path(td) / "lang.db")
            d.upsert_agent_request(555, "Ayşe Yılmaz", "05552223344")
            self.assertEqual(d.get_agent_lang(555), "tr")
            self.assertEqual(d.set_agent_lang(555, "de"), "de")
            self.assertEqual(d.get_agent_lang(555), "de")
            self.assertEqual(d.set_agent_lang(555, "fr"), "tr")
            self.assertEqual(d.get_agent_lang(555), "tr")

        prop = {
            "code": "EML-1042",
            "listing_type": "satilik",
            "property_type": "Daire",
            "title": "Alipaşa'da Güneş Gören Ferah 3+1 Daire",
            "city": "Kütahya",
            "district": "Merkez",
            "neighborhood": "Alipaşa",
            "price": 3850000,
            "currency": "TL",
            "rooms": "3+1",
            "gross_sqm": 140,
            "net_sqm": 120,
            "floor": "3. Kat",
            "features": "Asansör, Balkon, Yerden Isıtma",
            "description": "Güney cepheli masrafsız aile dairesi, okula yürüme mesafesinde.",
            "owner_name": "Hasan Kaya",
            "owner_phone": "0532 000 00 00",
            "owner_notes": "Pazarlık payı az, randevu ile gezdirilir.",
            "status": "aktif",
            "lat": 39.42,
            "lng": 29.98,
        }
        card_de = format_property_card(prop, include_owner=True, lang="de")
        self.assertIn("ZU VERKAUFEN", card_de)
        self.assertIn("Brutto 140 m² / Netto 120 m²", card_de)
        self.assertIn("Ausstattung:", card_de)
        self.assertIn("Eigentümer:", card_de)
        self.assertIn("Interne Notiz:", card_de)
        self.assertIn("In Google Maps öffnen", card_de)
        # İçerik metinleri birebir Türkçe korunmalı
        self.assertIn("Alipaşa'da Güneş Gören Ferah 3+1 Daire", card_de)
        self.assertIn("Güney cepheli masrafsız aile dairesi, okula yürüme mesafesinde.", card_de)
        self.assertIn("Asansör, Balkon, Yerden Isıtma", card_de)
        self.assertIn("Pazarlık payı az, randevu ile gezdirilir.", card_de)
        self.assertEqual(fsbo_status_label("yeni", "de"), "🆕 Ungeprüft")

        ikb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("➕ Portföy Ekle", callback_data="menu:add_prop")],
                [InlineKeyboardButton("⬜ Asansör", callback_data="srv:toggle:asansor")],
                [InlineKeyboardButton("EML-1042 • Merkez 3+1 • 3.850.000 TL", callback_data="prop:view:1")],
            ]
        )
        de_ikb = localize_kb(ikb, "de")
        self.assertEqual(de_ikb.inline_keyboard[0][0].text, "➕ Objekt hinzufügen")
        self.assertEqual(de_ikb.inline_keyboard[0][0].callback_data, "menu:add_prop")
        self.assertEqual(de_ikb.inline_keyboard[1][0].text, "⬜ Aufzug")
        self.assertEqual(de_ikb.inline_keyboard[2][0].text, "EML-1042 • Merkez 3+1 • 3.850.000 TL")

        rkb = ReplyKeyboardMarkup([["➕ Portföy Ekle", "📋 Portföyler", "📞 FSBO"], ["📸 Foto Görevleri", "🏠 Ana Menü"]])
        de_rkb = localize_kb(rkb, "de")
        de_texts = [c.text for r in de_rkb.keyboard for c in r]
        self.assertEqual(
            de_texts,
            ["➕ Objekt hinzufügen", "📋 Objekte", "📞 FSBO", "📸 Foto-Aufgaben", "🏠 Hauptmenü"],
        )
        self.assertTrue(matches_reply_btn("➕ Objekt hinzufügen", "➕ Portföy Ekle"))
        self.assertIsNotNone(re.match(reply_btn_regex("➕ Portföy Ekle"), "➕ Objekt hinzufügen"))
        self.assertIsNotNone(re.match(reply_btn_regex("➕ Portföy Ekle"), "➕ Portföy Ekle"))

    def test_listings_deck_and_client_mode_privacy(self) -> None:
        import asyncio
        import json
        import urllib.request
        from unittest.mock import patch

        import db_parts.requests_agents as ra_mod
        import services.ingest_server as ing_mod

        with tempfile.TemporaryDirectory() as td:
            d = Database(Path(td) / "props.db")
            uid = 900456
            d.upsert_agent_request(uid, "Tablet Danışman", "05554443322")
            d.set_agent_status(uid, "approved")
            d.set_agent_lang(uid, "tr")

            for i in range(30):
                p = d.add_property(
                    {
                        "listing_type": "kiralik" if i % 2 == 0 else "satilik",
                        "property_type": "Daire",
                        "city": "Kütahya",
                        "district": "Merkez",
                        "neighborhood": "Alipaşa",
                        "title": f"Sunum Portföyü #{i}",
                        "rooms": "3+1",
                        "gross_sqm": 140,
                        "net_sqm": 120,
                        "price": 3000000 + i * 50000,
                        "owner_name": f"Gizli Mal Sahibi #{i}",
                        "owner_phone": "0532 999 88 77",
                        "owner_notes": "Gizli iç komisyon notu",
                    }
                )
                d.update_property_field(p["id"], "eids_code", f"EIDS-{i}")
                if i == 29:
                    d.add_media(p["id"], "photo", "", telegram_file_id="fid_1", room_label="Salon", is_cover=1)
                    d.add_media(p["id"], "photo", "", telegram_file_id="fid_2", room_label="Mutfak", is_cover=0)

            all_props = d.list_properties(status="aktif", limit=0)
            self.assertEqual(len(all_props), 30)

            loop = asyncio.new_event_loop()
            server = None
            try:
                with (
                    patch.object(ing_mod, "db", d),
                    patch.object(ra_mod, "db", d, create=True),
                    patch.object(ing_mod.settings, "ingest_port", 0),
                    patch.object(ing_mod.settings, "ingest_api_key", "secret-prop-key"),
                ):
                    server = ing_mod.start_ingest_server(None, loop)
                    port = server.server_address[1]

                    # Danışman modu (limit=25, mal sahibi bilgileri görünür)
                    req_mgr = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/listings?uid={uid}&limit=25&client_mode=0",
                        headers={"X-Api-Key": "secret-prop-key"},
                    )
                    with urllib.request.urlopen(req_mgr, timeout=5) as r1:
                        m1 = json.loads(r1.read().decode("utf-8"))
                    self.assertEqual(m1["total"], 30)
                    self.assertEqual(len(m1["items"]), 25)
                    self.assertTrue(m1["has_more"])
                    self.assertEqual(m1["items"][0]["owner_phone"], "0532 999 88 77")
                    self.assertEqual(m1["items"][0]["photo_labels"], ["Salon", "Mutfak"])
                    self.assertTrue(m1["items"][0]["cover_url"].startswith("/media/prop/"))

                    # Sonraki 5 kayıt exclude_ids ile çekilir
                    excl = ",".join(str(x["id"]) for x in m1["items"])
                    req_p2 = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/listings?uid={uid}&limit=25&exclude_ids={excl}&client_mode=0",
                        headers={"X-Api-Key": "secret-prop-key"},
                    )
                    with urllib.request.urlopen(req_p2, timeout=5) as r2:
                        m2 = json.loads(r2.read().decode("utf-8"))
                    self.assertEqual(len(m2["items"]), 5)
                    self.assertFalse(m2["has_more"])

                    # Müşteri Sunum Modu: hassas mal sahibi alanları yanıttan tamamen temizlenmeli
                    req_cli = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/listings?uid={uid}&limit=25&client_mode=1",
                        headers={"X-Api-Key": "secret-prop-key"},
                    )
                    with urllib.request.urlopen(req_cli, timeout=5) as rc:
                        mc = json.loads(rc.read().decode("utf-8"))
                    self.assertEqual(len(mc["items"]), 25)
                    top = mc["items"][0]
                    for secret_k in ("owner_name", "owner_phone", "owner_notes", "eids_code", "portal_url"):
                        self.assertNotIn(secret_k, top)
                    self.assertEqual(top["title"], "Sunum Portföyü #29")
            finally:
                if server is not None:
                    server.shutdown()
                    server.server_close()
                loop.close()


if __name__ == "__main__":
    unittest.main()
