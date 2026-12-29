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


if __name__ == "__main__":
    unittest.main()
