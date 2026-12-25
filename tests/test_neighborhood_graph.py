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
            d = Database(Path(td) / "sync.db")
            url = "https://www.sahibinden.com/ilan/emlak-konut-satilik-987654321/detay"
            d.upsert_review_listing(
                {
                    "url": url,
                    "external_id": "987654321",
                    "title": "Zafertepe Satılık 3+1 Daire",
                    "price": 3200000,
                    "location_text": "Kütahya / Merkez / Zafertepe",
                }
            )
            fsbo = d.add_fsbo_lead(
                {
                    "owner_name": "İlan Sahibi",
                    "phone": "",
                    "district": "Kütahya / Merkez / Zafertepe",
                    "property_type": "Daire",
                    "price": 3200000,
                    "listing_url": url,
                    "external_id": "",
                }
            )
            self.assertEqual(fsbo["phone"], "")

            # Detay + telefon sonradan geldiginde hem updated_items'a dusmeli hem fsbo_leads guncellenmeli
            res = d.upsert_review_listings_batch(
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
                            "https://i0.shbdn.com/photos/1.jpg",
                            "https://i0.shbdn.com/photos/2.jpg",
                        ],
                    }
                ]
            )
            self.assertEqual(len(res["updated_items"]), 1)
            self.assertEqual(res["skipped"], 0)
            updated_fsbo = d.get_fsbo_lead(fsbo["id"])
            self.assertEqual(updated_fsbo["phone"], "0555 123 45 67")
            self.assertEqual(updated_fsbo["owner_name"], "Mehmet Bey")
            self.assertEqual(updated_fsbo["gross_sqm"], 145)
            self.assertEqual(updated_fsbo["net_sqm"], 125)
            self.assertEqual(updated_fsbo["price"], 3150000)
            self.assertEqual(updated_fsbo["external_id"], "987654321")
            self.assertIn("https://i0.shbdn.com/photos/2.jpg", updated_fsbo["photo_urls_json"])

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


if __name__ == "__main__":
    unittest.main()
