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
            self.assertEqual([r["state"] for r in chk], ["needs_detail", "agency", "complete", "new"])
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


if __name__ == "__main__":
    unittest.main()
