from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from database import Database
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


if __name__ == "__main__":
    unittest.main()
