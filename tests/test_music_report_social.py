from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import config
from database import Database
from office import ui as office_ui
from services import ingest_server
from services.content_generator import generate_social_pack


class MusicReportSocialTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self._tmp.name) / "test.db")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_music_tracks_crud_and_default_switch(self) -> None:
        t1 = self.db.upsert_music_track("Warm Piano", "tg_audio_1", channel_message_id=101, duration=45, is_default=True, added_by=1)
        t2 = self.db.upsert_music_track("Soft LoFi", "tg_audio_2", channel_message_id=102, duration=60, is_default=False, added_by=1)

        tracks = self.db.list_music_tracks(limit=20)
        self.assertEqual(len(tracks), 2)
        d = self.db.get_default_music_track()
        self.assertIsNotNone(d)
        self.assertEqual(d["id"], t1["id"])

        # Switch default to track 2
        self.db.set_default_music_track(t2["id"])
        d2 = self.db.get_default_music_track()
        self.assertIsNotNone(d2)
        self.assertEqual(d2["id"], t2["id"])

        # Upsert with same file_id updates instead of creating duplicate
        t2_upd = self.db.upsert_music_track("Soft LoFi v2", "tg_audio_2", channel_message_id=102, duration=62)
        self.assertEqual(t2_upd["id"], t2["id"])
        self.assertEqual(t2_upd["title"], "Soft LoFi v2")
        self.assertEqual(len(self.db.list_music_tracks(limit=20)), 2)

        # Delete
        self.db.delete_music_track(t1["id"])
        self.assertEqual(len(self.db.list_music_tracks(limit=20)), 1)

    def test_app_settings_and_load_runtime_settings(self) -> None:
        self.db.set_app_setting("office_auth_no", "4300987")
        self.db.set_app_setting("music_channel_id", "-1001234567890")
        self.assertEqual(self.db.get_app_setting("office_auth_no"), "4300987")

        with (
            patch.object(office_ui, "db", self.db),
            patch.object(config.settings, "office_auth_no", ""),
            patch.object(config.settings, "music_channel_id", 0),
        ):
            office_ui.load_runtime_settings()
            self.assertEqual(config.settings.office_auth_no, "4300987")
            self.assertEqual(config.settings.music_channel_id, -1001234567890)

    def test_weekly_performance_and_html_report(self) -> None:
        uid = 555001
        self.db.upsert_agent_request(uid, "Ayşe Yılmaz", "05551112233")
        self.db.set_agent_status(uid, "approved")

        lead1 = self.db.add_fsbo_lead(
            {
                "listing_url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-101/detay",
                "district": "Kütahya / Merkez / Alipaşa Mah.",
                "owner_name": "Mehmet",
                "phone": "05001112233",
                "property_type": "Daire",
                "price": 3200000,
                "status": "yeni",
            }
        )
        lead2 = self.db.add_fsbo_lead(
            {
                "listing_url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-102/detay",
                "district": "Kütahya / Merkez / Fatih Mah.",
                "owner_name": "Emlak Ofisi ABC",
                "phone": "05002223344",
                "property_type": "Daire",
                "price": 2900000,
                "status": "yeni",
            }
        )
        # Assigning logs 'assign' which should NOT increment fsbo_actions
        self.db.assign_fsbo_lead(lead1["id"], uid)
        self.db.update_fsbo_lead_action(lead1["id"], "gorusuldu", "", "İlk görüşme yapıldı", assigned_to=uid)
        self.db.update_fsbo_lead_action(lead1["id"], "randevu", "", "Yarın saat 14:00", assigned_to=uid)
        self.db.update_fsbo_lead_action(lead2["id"], "emlak_ofisi", "", "", assigned_to=uid)

        p1 = self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Merkezde Ferah 3+1",
                "rooms": "3+1",
                "price": 4100000,
                "created_by": uid,
            }
        )
        p2 = self.db.add_property(
            {
                "listing_type": "kiralik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Fatih",
                "title": "Kiralık 2+1",
                "rooms": "2+1",
                "price": 18000,
                "created_by": uid,
            }
        )
        self.db.update_property_status(p2["id"], "satildi")
        self.db.add_client_request(
            {
                "client_name": "Kemal Demir",
                "phone": "05321234567",
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "rooms": "3+1",
                "max_price": 4500000,
                "created_by": uid,
            }
        )

        rep = self.db.get_weekly_performance(days=7)
        tot = rep["totals"]
        self.assertEqual(tot["fsbo_actions"], 3)
        self.assertEqual(tot["contacted"], 1)
        self.assertEqual(tot["appointments"], 1)
        self.assertEqual(tot["agency_filtered"], 1)
        self.assertEqual(tot["props_added"], 2)
        self.assertEqual(tot["props_sold"], 1)
        self.assertEqual(tot["reqs_added"], 1)

        html_tr = office_ui.format_weekly_report_html(rep, lang="tr")
        html_de = office_ui.format_weekly_report_html(rep, lang="de")
        self.assertIn("Ayşe Yılmaz", html_tr)
        self.assertIn("Ayşe Yılmaz", html_de)
        self.assertIn("Wöchentlicher", html_de)

    def test_notify_ingested_stops_dm_spam(self) -> None:
        mock_bot = MagicMock()
        mock_bot.send_message = AsyncMock()
        mock_app = MagicMock(bot=mock_bot)

        with (
            patch.object(ingest_server, "db", self.db),
            patch.object(ingest_server, "post_fsbo_item_to_channel", AsyncMock()) as mock_ch,
            patch.object(config.settings, "review_channel_id", 0),
        ):
            asyncio.run(
                ingest_server._notify_ingested(
                    mock_app,
                    target_id=9223865643,
                    added_items=[{"id": 1, "title": "Yeni FSBO"}],
                    updated_items=[{"id": 2, "title": "Güncellenmiş FSBO"}],
                    skipped=0,
                )
            )
            mock_bot.send_message.assert_not_called()
            mock_ch.assert_not_called()

        # When review_channel_id is configured, only non-agency newly added items go to channel (still NO user DM)
        with (
            patch.object(ingest_server, "db", self.db),
            patch.object(ingest_server, "post_fsbo_item_to_channel", AsyncMock()) as mock_ch,
            patch.object(config.settings, "review_channel_id", -100999888777),
        ):
            asyncio.run(
                ingest_server._notify_ingested(
                    mock_app,
                    target_id=9223865643,
                    added_items=[
                        {"id": 1, "title": "Yeni FSBO", "seller_type": "Sahibinden"},
                        {"id": 2, "title": "Emlak Ofisinden", "seller_type": "Emlak Ofisi"},
                    ],
                    updated_items=[],
                    skipped=0,
                )
            )
            mock_bot.send_message.assert_not_called()
            self.assertEqual(mock_ch.await_count, 1)

    def test_generate_social_pack_de_en_preserves_verbatim_content(self) -> None:
        prop = {
            "id": 42,
            "code": "EML-1042",
            "listing_type": "satilik",
            "property_type": "Daire",
            "city": "Kütahya",
            "district": "Merkez",
            "neighborhood": "Alipaşa",
            "title": "Alipaşa Caddesi Üzerinde Güney Cephe Özel Daire",
            "rooms": "3+1",
            "gross_sqm": 145,
            "net_sqm": 125,
            "floor": "4. Kat",
            "features": "Yerden Isıtma, Asansörlü, Kapalı Garaj",
            "description": "Özgün Türkçe açıklama metni aynen korunmalıdır.",
            "price": 4650000,
            "currency": "TL",
            "eids_code": "12345678",
            "portal_url": "",
        }
        with patch.object(config.settings, "office_auth_no", "4300111"):
            de_pack = generate_social_pack(prop, lang="de")
            en_pack = generate_social_pack(prop, lang="en")

        self.assertIn("ZU VERKAUFEN", de_pack["instagram"])
        self.assertIn("Gewerbeerlaubnis-Nr.: 4300111", de_pack["instagram"])
        self.assertIn("FOR SALE", en_pack["instagram"])
        self.assertIn("License No: 4300111", en_pack["whatsapp"])
        for pack in (de_pack, en_pack):
            self.assertIn(prop["title"], pack["instagram"])
            self.assertIn(prop["description"], pack["instagram"])
            self.assertIn("Yerden Isıtma", pack["whatsapp"])
            self.assertIn(prop["description"], pack["portal"])

    def test_office_overview_includes_weekly_report_http(self) -> None:
        uid = 9223865643
        self.db.upsert_agent_request(uid, "Admin Test", "05550000000")
        self.db.set_agent_status(uid, "approved")
        self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Overview Test Ev",
                "price": 3500000,
                "created_by": uid,
            }
        )
        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(config.settings, "ingest_api_key", "test-secret-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (uid,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                self.assertIsNotNone(srv)
                port = srv.server_address[1]
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/office-overview?uid={uid}",
                    headers={"X-Api-Key": "test-secret-key"},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(payload["ok"])
                self.assertIn("weekly_report", payload)
                self.assertEqual(payload["weekly_report"]["totals"]["props_added"], 1)
                self.assertEqual(payload["weekly_report"]["advisors"][0]["full_name"], "Admin Test")
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()

    def test_bidirectional_offset_pagination_http(self) -> None:
        uid = 9223865643
        self.db.upsert_agent_request(uid, "Admin Test", "05550000000")
        self.db.set_agent_status(uid, "approved")
        for i in range(12):
            self.db.add_fsbo_lead(
                {
                    "listing_url": f"https://www.sahibinden.com/ilan/emlak-konut-satilik-{2000 + i}/detay",
                    "district": "Kütahya / Merkez / Alipaşa Mah.",
                    "title": f"FSBO İlan {i + 1}",
                    "owner_name": f"Sahip {i + 1}",
                    "phone": f"05000001{i:03d}",
                    "property_type": "Daire",
                    "price": 3000000 + i * 50000,
                    "status": "yeni",
                }
            )
        for j in range(7):
            self.db.add_property(
                {
                    "listing_type": "satilik",
                    "property_type": "Daire",
                    "city": "Kütahya",
                    "district": "Merkez",
                    "neighborhood": "Alipaşa",
                    "title": f"Portföy {j + 1}",
                    "price": 4000000 + j * 100000,
                    "created_by": uid,
                }
            )
        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(config.settings, "ingest_api_key", "test-secret-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (uid,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                port = srv.server_address[1]

                # FSBO tail slice: offset=7&limit=5 out of 12 (items 8..12)
                req1 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/swipe-cards?uid={uid}&tab=cards&limit=5&offset=7",
                    headers={"X-Api-Key": "test-secret-key"},
                )
                with urllib.request.urlopen(req1, timeout=5) as r1:
                    d1 = json.loads(r1.read().decode("utf-8"))
                self.assertEqual(d1["total"], 12)
                self.assertEqual(d1["offset"], 7)
                self.assertEqual(len(d1["items"]), 5)
                self.assertFalse(d1["has_more"])

                # FSBO head slice: offset=0&limit=5 has_more=True
                req2 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/swipe-cards?uid={uid}&tab=cards&limit=5&offset=0",
                    headers={"X-Api-Key": "test-secret-key"},
                )
                with urllib.request.urlopen(req2, timeout=5) as r2:
                    d2 = json.loads(r2.read().decode("utf-8"))
                self.assertEqual(d2["total"], 12)
                self.assertEqual(len(d2["items"]), 5)
                self.assertTrue(d2["has_more"])
                self.assertTrue(set(x["id"] for x in d1["items"]).isdisjoint(x["id"] for x in d2["items"]))

                # Listings slice: offset=5&limit=5 out of 7 (2 items left at tail)
                req3 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/listings?uid={uid}&status=aktif&limit=5&offset=5",
                    headers={"X-Api-Key": "test-secret-key"},
                )
                with urllib.request.urlopen(req3, timeout=5) as r3:
                    d3 = json.loads(r3.read().decode("utf-8"))
                self.assertEqual(d3["total"], 7)
                self.assertEqual(d3["offset"], 5)
                self.assertEqual(len(d3["items"]), 2)
                self.assertFalse(d3["has_more"])
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()


if __name__ == "__main__":
    unittest.main()
