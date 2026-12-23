from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import config
from database import Database
from services import publish_worker, social_publisher, whatsapp_publisher


class PublishQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self._tmp.name) / "test.db")
        self.prop = self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Test Satılık 3+1 Daire",
                "rooms": "3+1",
                "area_sqm": 130,
                "price": 4200000,
                "created_by": 9223865643,
            }
        )
        self.media_id = self.db.add_media(self.prop["id"], "photo", "tg_file_1", "", is_cover=True)
        self._patches = [
            patch.object(social_publisher, "db", self.db),
            patch.object(whatsapp_publisher, "db", self.db),
            patch.object(publish_worker, "db", self.db),
            patch.object(config.settings, "media_public_base_url", "https://cdn.example.com"),
            patch.object(config.settings, "ig_user_id", "ig_123"),
            patch.object(config.settings, "ig_access_token", "ig_tok"),
            patch.object(config.settings, "fb_page_id", "fb_123"),
            patch.object(config.settings, "fb_page_token", "fb_tok"),
            patch.object(config.settings, "tiktok_access_token", "tt_tok"),
            patch.object(config.settings, "waha_url", "http://localhost:3000"),
            patch.object(config.settings, "whatsapp_channel_id", "123@newsletter"),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def _run_pending_once(self) -> None:
        for job in self.db.list_pending_publishes(limit=20):
            jid = int(job["id"])
            try:
                ext_id = publish_worker._dispatch_sync(job)
                self.db.mark_publish_result(jid, "sent", external_post_id=ext_id)
            except Exception as exc:
                self.db.mark_publish_result(jid, "failed", error_msg=str(exc))

    def test_successful_publish_sets_sent_and_stats(self) -> None:
        ok_resp = MagicMock(status_code=200)
        ok_resp.json.return_value = {"id": "post_ok_1", "data": {"publish_id": "tt_1"}}
        with patch("httpx.Client.post", return_value=ok_resp) as mock_post:
            social_publisher.enqueue_listing_publish(
                self.prop, ["instagram", "facebook", "tiktok", "whatsapp"]
            )
            self._run_pending_once()
            self.assertEqual(mock_post.call_count, 5)  # IG container + publish, FB, TikTok, WA

        hist = self.db.list_property_publish_history(self.prop["id"])
        self.assertEqual(len(hist), 4)
        self.assertTrue(all(h["status"] == "sent" for h in hist))

        stats = self.db.get_publish_stats()
        self.assertEqual(stats["pending"], 0)
        self.assertEqual(stats["sent_today"], 4)
        self.assertEqual(stats["whatsapp_today"], 1)
        self.assertEqual(stats["whatsapp_remaining"], 49)

    def test_transient_errors_retry_twice_then_fail_on_third(self) -> None:
        jobs = self.db.enqueue_publish(self.prop["id"], ["facebook"])
        jid = jobs[0]["id"]

        with patch("httpx.Client.post", side_effect=RuntimeError("network timeout")):
            # Deneme 1 -> attempts=1, status='pending', next_attempt_at dolu (hemen listelenmez)
            self._run_pending_once()
            row1 = self.db.list_property_publish_history(self.prop["id"])[0]
            self.assertEqual(row1["status"], "pending")
            self.assertEqual(row1["attempts"], 1)
            self.assertTrue(row1["next_attempt_at"])
            self.assertEqual(self.db.list_pending_publishes(), [])

            # Backoff süresinin dolduğunu simüle edip Deneme 2
            with self.db.connect() as conn:
                conn.execute("UPDATE publish_queue SET next_attempt_at = '2000-01-01T00:00:00' WHERE id = ?", (jid,))
            self._run_pending_once()
            row2 = self.db.list_property_publish_history(self.prop["id"])[0]
            self.assertEqual(row2["status"], "pending")
            self.assertEqual(row2["attempts"], 2)

            # Backoff süresinin dolduğunu simüle edip Deneme 3 -> kalıcı 'failed'
            with self.db.connect() as conn:
                conn.execute("UPDATE publish_queue SET next_attempt_at = '2000-01-01T00:00:00' WHERE id = ?", (jid,))
            self._run_pending_once()
            row3 = self.db.list_property_publish_history(self.prop["id"])[0]
            self.assertEqual(row3["status"], "failed")
            self.assertEqual(row3["attempts"], 3)

        stats = self.db.get_publish_stats()
        self.assertEqual(stats["failed_last_24h"], 1)
        self.assertEqual(stats["by_platform"]["facebook"]["failed_24h"], 1)

    def test_whatsapp_daily_limit_blocks_at_50(self) -> None:
        jobs = self.db.enqueue_publish(self.prop["id"], ["whatsapp"] * 50)
        for j in jobs:
            self.db.mark_publish_result(j["id"], "sent", external_post_id="wa_x")

        stats = self.db.get_publish_stats()
        self.assertEqual(stats["whatsapp_today"], 50)
        self.assertEqual(stats["whatsapp_remaining"], 0)
        with self.assertRaises(RuntimeError):
            whatsapp_publisher.send_to_channel("51. mesaj engellenmeli")


if __name__ == "__main__":
    unittest.main()
