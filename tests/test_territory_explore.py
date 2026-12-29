import os
import tempfile
import unittest

from database import Database


class TerritoryExploreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.db = Database(self.tmp.name)
        # Admin = 100, Agent A = 201 (Alipaşa), Agent B = 202 (Bölücek)
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO agents (telegram_user_id, full_name, phone, role, status, assigned_regions, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (100, "Admin Patron", "05000000000", "admin", "approved", "", "2026-01-01"),
            )
            conn.execute(
                "INSERT INTO agents (telegram_user_id, full_name, phone, role, status, assigned_regions, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (201, "Ali Danışman", "05001111111", "agent", "approved", "Alipaşa", "2026-01-01"),
            )
            conn.execute(
                "INSERT INTO agents (telegram_user_id, full_name, phone, role, status, assigned_regions, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (202, "Veli Danışman", "05002222222", "agent", "approved", "Bölücek", "2026-01-01"),
            )

        self.items = [
            {"id": 1, "district": "Merkez / Alipaşa Mah.", "status": "yeni", "assigned_to": 0},
            {"id": 2, "district": "Merkez / Bölücek Mah.", "status": "yeni", "assigned_to": 0},
            {"id": 3, "district": "Merkez / Yunusemre Mah.", "status": "yeni", "assigned_to": 0},
        ]

    def tearDown(self):
        try:
            os.unlink(self.tmp.name)
        except OSError:
            pass

    def test_admin_sees_all_unlocked(self):
        out, meta = self.db.annotate_explore_items_for_agent(100, self.items)
        self.assertEqual(len(out), 3)
        self.assertTrue(all(not x["read_only"] for x in out))
        self.assertTrue(meta["explore_mode"])

    def test_agent_a_sees_all_neighborhoods_with_territory_protection(self):
        out, meta = self.db.annotate_explore_items_for_agent(201, self.items)
        self.assertEqual(len(out), 3)
        by_id = {x["id"]: x for x in out}

        # Own neighborhood (Alipaşa) is unlocked
        self.assertFalse(by_id[1]["read_only"])
        self.assertEqual(by_id[1]["territory_reason"], "")

        # Other agent's neighborhood (Bölücek -> Veli) is read_only with owner info
        self.assertTrue(by_id[2]["read_only"])
        self.assertEqual(by_id[2]["territory_owner_id"], 202)
        self.assertEqual(by_id[2]["territory_owner_name"], "Veli Danışman")
        self.assertEqual(by_id[2]["territory_reason"], "other_agent")

        # Unassigned neighborhood (Yunusemre) is read_only while own has unfinished 'yeni'
        self.assertTrue(by_id[3]["read_only"])
        self.assertEqual(by_id[3]["territory_reason"], "own_unfinished")

    def test_agent_a_unassigned_unlocks_when_own_finished(self):
        finished_items = [
            {"id": 1, "district": "Merkez / Alipaşa Mah.", "status": "gorusuldu", "assigned_to": 201},
            {"id": 2, "district": "Merkez / Bölücek Mah.", "status": "yeni", "assigned_to": 0},
            {"id": 3, "district": "Merkez / Yunusemre Mah.", "status": "yeni", "assigned_to": 0},
        ]
        out, _ = self.db.annotate_explore_items_for_agent(201, finished_items)
        by_id = {x["id"]: x for x in out}
        # Bölücek still locked to Veli
        self.assertTrue(by_id[2]["read_only"])
        self.assertEqual(by_id[2]["territory_owner_id"], 202)
        # Yunusemre is now unlocked since own region has no 'yeni'
        self.assertFalse(by_id[3]["read_only"])

    def test_check_fsbo_territory_access_blocks_mutation_on_other_agent_region(self):
        acc_other = self.db.check_fsbo_territory_access(201, self.items[1], "district")
        self.assertTrue(acc_other["read_only"])
        self.assertEqual(acc_other["territory_owner_id"], 202)
        self.assertEqual(acc_other["territory_owner_name"], "Veli Danışman")

        acc_own = self.db.check_fsbo_territory_access(201, self.items[0], "district")
        self.assertFalse(acc_own["read_only"])

    def test_normalizer_no_false_yali_or_depo_and_semt_mh_parsing(self):
        from services.normalizer import normalize_property_type, parse_location_text

        self.assertEqual(
            normalize_property_type("Eşyalı 2+1 Kiralık Daire Depozito Yok https://www.sahibinden.com/ilan/emlak-konut-kiralik-esyali-123/detay"),
            "Daire",
        )
        self.assertEqual(normalize_property_type("Full eşyalı sıfır boyalı daire"), "Daire")
        self.assertEqual(normalize_property_type("Boğazda Satılık Yalı"), "Yalı")
        self.assertEqual(normalize_property_type("Kiralık 1+1 depozito 1 kira"), "Daire")

        p1 = parse_location_text("Alipaşa / Dumlupınar Mh.")
        self.assertEqual(p1["neighborhood"], "Dumlupınar")
        p2 = parse_location_text("Ağaçköy / Bölücek Mh.")
        self.assertEqual(p2["neighborhood"], "Bölücek")
        p3 = parse_location_text("Köyler / Soğukçeşme Köyü")
        self.assertEqual(p3["neighborhood"], "Soğukçeşme")

    def test_contacts_phonebook_multi_listing_and_blacklist_guard(self):
        # 2 farklı ilan aynı telefonla gelsin -> rehberde multi_listing=1 ve count=2 görünmeli
        self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-11111111/detay",
                "title": "Alipaşa 3+1 Daire",
                "district": "Merkez / Alipaşa Mah.",
                "price": 2800000,
                "advertiser_name": "Mehmet Yılmaz",
                "advertiser_phone": "0532 111 22 33",
                "seller_type": "Sahibinden",
            }
        )
        self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-22222222/detay",
                "title": "Meydan 2+1 Daire",
                "district": "Merkez / Meydan Mah.",
                "price": 2100000,
                "advertiser_name": "Mehmet Yılmaz",
                "advertiser_phone": "+90 532 111 22 33",
                "seller_type": "Sahibinden",
            }
        )
        counts = self.db.get_phone_listing_counts(["05321112233"])
        self.assertEqual(counts["5321112233"]["count"], 2)

        res_multi = self.db.list_contacts(only_multi=True, user_id=100)
        self.assertEqual(res_multi["summary"]["multi_listing"], 1)
        self.assertEqual(len(res_multi["items"]), 1)
        self.assertEqual(res_multi["items"][0]["fsbo_count"], 2)

        # Kara listeye al -> mevcut açık ilanları olumsuz yapmalı
        self.db.set_contact_blacklist("0532 111 22 33", blacklisted=True, reason="Bir daha aramayın dedi", user_id=100)
        detail = self.db.get_contact_detail_by_phone("5321112233", user_id=100)
        self.assertTrue(all(x["status"] == "olumsuz" for x in detail["fsbo_items"]))

        # Aynı numara 3. yeni ilanı açarsa otomatik olumsuz olarak kapanmalı (FSBO'ya düşmemeli)
        row3, created3 = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-33333333/detay",
                "title": "Yeni 3. İlan",
                "district": "Merkez / Servi Mah.",
                "price": 2500000,
                "advertiser_name": "Mehmet Yılmaz",
                "advertiser_phone": "0 (532) 111 22 33",
                "seller_type": "Sahibinden",
            }
        )
        self.assertTrue(created3)
        self.assertEqual(row3["status"], "olumsuz")


if __name__ == "__main__":
    unittest.main()
