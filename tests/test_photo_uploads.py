from __future__ import annotations

import asyncio
import base64
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from PIL import Image

import config
from database import Database
from office import wizard_add_prop, wizard_media_edit
from services import archive as archive_svc
from services import ingest_server
from services.telegram_media import extract_message_media_entry


def _make_image_bytes(fmt: str = "PNG", mode: str = "RGBA", size: tuple[int, int] = (40, 24)) -> bytes:
    im = Image.new(mode, size, (210, 175, 90, 255) if mode == "RGBA" else (210, 175, 90))
    buf = BytesIO()
    im.save(buf, format=fmt)
    return buf.getvalue()


class PhotoUploadFlowsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._media_dir = Path(self._tmp.name) / "media"
        self._media_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(Path(self._tmp.name) / "test.db")
        self.uid = 9223865643
        self.db.upsert_agent_request(self.uid, "Admin Test", "05550000000")
        self.db.set_agent_status(self.uid, "approved")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_mini_app_photo_upload_cover_delete_and_serve_http(self) -> None:
        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(ingest_server, "MEDIA_DIR", self._media_dir),
                patch.object(config.settings, "ingest_api_key", "test-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (self.uid,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                self.assertIsNotNone(srv)
                port = srv.server_address[1]

                # 1. Create active listing via POST /api/listings -> creates photo_task until photo arrives
                req_create = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/listings",
                    data=json.dumps(
                        {
                            "telegram_user_id": self.uid,
                            "listing_type": "satilik",
                            "property_type": "Daire",
                            "title": "Mini App Foto Test 3+1",
                            "price": 4500000,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Api-Key": "test-key"},
                    method="POST",
                )
                with urllib.request.urlopen(req_create, timeout=5) as r:
                    created = json.loads(r.read().decode("utf-8"))
                self.assertTrue(created["ok"])
                prop_id = created["item"]["id"]
                self.assertEqual(len(self.db.list_photo_tasks(self.uid)), 1)

                # 2. Invalid image should return HTTP 400 invalid_image
                req_bad = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/listings/{prop_id}/photos",
                    data=json.dumps(
                        {
                            "telegram_user_id": self.uid,
                            "data_base64": "data:image/jpeg;base64," + base64.b64encode(b"not-an-image-payload").decode("ascii"),
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Api-Key": "test-key"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_err:
                    urllib.request.urlopen(req_bad, timeout=5)
                self.assertEqual(ctx_err.exception.code, 400)
                ctx_err.exception.close()

                # 3. Upload 2 PNG/RGBA images (gallery multi-upload simulation) -> converted to JPEG, file_path set, telegram_file_id empty (NOT swapped!)
                png_b64 = "data:image/png;base64," + base64.b64encode(_make_image_bytes("PNG", "RGBA")).decode("ascii")
                mids = []
                for _ in range(2):
                    req_up = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/listings/{prop_id}/photos",
                        data=json.dumps({"telegram_user_id": self.uid, "data_base64": png_b64}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Api-Key": "test-key"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req_up, timeout=5) as r:
                        up_res = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(up_res["ok"])
                    mids.append(int(up_res["media_id"]))

                self.assertEqual(len(self.db.list_photo_tasks(self.uid)), 0)
                media_rows = self.db.get_property_media(prop_id)
                self.assertEqual(len(media_rows), 2)
                self.assertNotEqual(media_rows[0]["file_path"], "")
                self.assertEqual(media_rows[0]["telegram_file_id"], "")
                self.assertTrue(Path(media_rows[0]["file_path"]).exists())
                self.assertEqual(media_rows[0]["is_cover"], 1)
                self.assertEqual(media_rows[1]["is_cover"], 0)

                # 4. Serve via GET /media/prop/{id} -> returns valid JPEG
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/media/prop/{mids[0]}", timeout=5) as r:
                    served = r.read()
                    self.assertEqual(r.status, 200)
                    self.assertEqual(r.headers.get("Content-Type"), "image/jpeg")
                    self.assertTrue(served.startswith(b"\xff\xd8\xff"))

                # 5. Switch cover to second photo
                req_cov = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/listings/{prop_id}/photos/{mids[1]}/cover",
                    data=json.dumps({"telegram_user_id": self.uid}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Api-Key": "test-key"},
                    method="POST",
                )
                with urllib.request.urlopen(req_cov, timeout=5) as r:
                    self.assertTrue(json.loads(r.read().decode("utf-8"))["ok"])
                by_id = {m["id"]: m for m in self.db.get_property_media(prop_id)}
                self.assertEqual(by_id[mids[1]]["is_cover"], 1)
                self.assertEqual(by_id[mids[0]]["is_cover"], 0)

                # 6. Delete both photos -> removes disk file, removes DB row, restores photo_task on 0 remaining
                for mid_del in (mids[1], mids[0]):
                    req_del = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/listings/{prop_id}/photos/{mid_del}/delete",
                        data=json.dumps({"telegram_user_id": self.uid}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Api-Key": "test-key"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req_del, timeout=5) as r:
                        self.assertTrue(json.loads(r.read().decode("utf-8"))["ok"])
                self.assertEqual(len(self.db.get_property_media(prop_id)), 0)
                self.assertEqual(len(self.db.list_photo_tasks(self.uid)), 1)
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()

    def test_telegram_document_gallery_and_camera_wizard_zero_disk_archival(self) -> None:
        png_bytes = _make_image_bytes("PNG", "RGBA", (30, 20))
        tg_file_doc = MagicMock()
        tg_file_doc.download_as_bytearray = AsyncMock(return_value=bytearray(png_bytes))

        mock_bot = MagicMock()
        mock_bot.get_file = AsyncMock(return_value=tg_file_doc)
        sent_photo_msg = MagicMock(message_id=777, photo=[SimpleNamespace(file_id="tg_real_photo_fid")])
        mock_bot.send_photo = AsyncMock(return_value=sent_photo_msg)

        # Unsupported document should raise ValueError
        bad_doc_msg = SimpleNamespace(
            photo=[],
            video=None,
            document=SimpleNamespace(file_id="doc_pdf", mime_type="application/pdf", file_name="tapu.pdf"),
        )
        with self.assertRaises(ValueError):
            asyncio.run(extract_message_media_entry(mock_bot, bad_doc_msg, self._media_dir / "_staging"))

        # Image uploaded from gallery as Document -> converted to normalized JPEG staging file
        doc_img_msg = SimpleNamespace(
            photo=[],
            video=None,
            document=SimpleNamespace(file_id="doc_img_1", mime_type="image/png", file_name="salon.png"),
            message_id=10,
            reply_text=AsyncMock(return_value=SimpleNamespace(message_id=11)),
        )
        native_photo_msg = SimpleNamespace(
            photo=[SimpleNamespace(file_id="native_cam_fid")],
            video=None,
            document=None,
            message_id=12,
            reply_text=AsyncMock(return_value=SimpleNamespace(message_id=13)),
        )

        context = MagicMock()
        context.bot = mock_bot
        context.chat_data = {}
        context.user_data = {
            "new_prop": {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "TG Kamera ve Dosya Test",
                "price": 3900000,
                "created_by": self.uid,
            },
            "new_prop_media": [],
            "upload_mode": "batch",
            "room_queue": ["Genel"],
            "room_idx": 0,
        }

        upd1 = SimpleNamespace(effective_user=SimpleNamespace(id=self.uid), message=doc_img_msg)
        upd2 = SimpleNamespace(effective_user=SimpleNamespace(id=self.uid), message=native_photo_msg)
        fin_query = MagicMock()
        fin_query.from_user = SimpleNamespace(id=self.uid)
        fin_query.answer = AsyncMock()
        fin_query.edit_message_text = AsyncMock()
        upd_fin = SimpleNamespace(callback_query=fin_query)

        with (
            patch.object(wizard_add_prop, "db", self.db),
            patch.object(wizard_add_prop, "MEDIA_DIR", self._media_dir),
            patch.object(wizard_add_prop, "notify_matching_customers", AsyncMock(return_value=0)),
            patch.object(archive_svc, "db", self.db),
            patch.object(config.settings, "raw_archive_channel_id", -100999111222),
        ):
            asyncio.run(wizard_add_prop.add_prop_receive_media(upd1, context))
            asyncio.run(wizard_add_prop.add_prop_receive_media(upd2, context))
            self.assertEqual(len(context.user_data["new_prop_media"]), 2)
            staged_path = Path(context.user_data["new_prop_media"][0]["file_path"])
            self.assertTrue(staged_path.exists())
            self.assertTrue(staged_path.read_bytes().startswith(b"\xff\xd8\xff"))

            asyncio.run(wizard_add_prop.add_prop_finish(upd_fin, context))

        props = self.db.list_properties(limit=5)
        self.assertEqual(len(props), 1)
        media = self.db.get_property_media(props[0]["id"])
        self.assertEqual(len(media), 2)
        # First photo auto-marked as cover, archived as real Telegram photo file_id, and disk file cleaned up!
        self.assertEqual(media[0]["is_cover"], 1)
        self.assertEqual(media[0]["telegram_file_id"], "tg_real_photo_fid")
        self.assertEqual(media[0]["file_path"], "")
        self.assertFalse(staged_path.exists())
        self.assertEqual(media[1]["telegram_file_id"], "native_cam_fid")

        # Also test add_more_media_receive with Document image
        doc_img_msg2 = SimpleNamespace(
            photo=[],
            video=None,
            document=SimpleNamespace(file_id="doc_img_2", mime_type="image/png", file_name="mutfak.png"),
            message_id=20,
            reply_text=AsyncMock(return_value=SimpleNamespace(message_id=21)),
        )
        upd_more = SimpleNamespace(effective_user=SimpleNamespace(id=self.uid), message=doc_img_msg2)
        ctx_more = MagicMock()
        ctx_more.bot = mock_bot
        ctx_more.user_data = {"add_more_prop_id": props[0]["id"], "add_more_count": 0}
        with (
            patch.object(wizard_media_edit, "db", self.db),
            patch.object(wizard_media_edit, "MEDIA_DIR", self._media_dir),
            patch.object(archive_svc, "db", self.db),
            patch.object(config.settings, "raw_archive_channel_id", -100999111222),
        ):
            asyncio.run(wizard_media_edit.add_more_media_receive(upd_more, ctx_more))
        self.assertEqual(len(self.db.get_property_media(props[0]["id"])), 3)

    def test_devren_types_dues_land_fields_and_property_type_matching(self) -> None:
        from services.content_generator import generate_social_pack
        from services.formatting import format_property_card

        shop = self.db.add_property(
            {
                "listing_type": "devren_kiralik",
                "property_type": "İşyeri",  # legacy spelling should normalize to İş Yeri
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Cadde Üzeri Devren Kiralık Kafe",
                "gross_sqm": 140,
                "net_sqm": 120,
                "dues": 1500,
                "building_age": "5-10",
                "heating": "Kombi (Doğalgaz)",
                "price": 950000,
                "created_by": self.uid,
            }
        )
        self.assertEqual(shop["listing_type"], "devren_kiralik")
        self.assertEqual(shop["property_type"], "İş Yeri")
        self.assertEqual(shop["dues"], 1500)

        land = self.db.add_property(
            {
                "listing_type": "kat_karsiligi",
                "property_type": "Arsa",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Bölücek",
                "title": "Köşe Parsel Konut İmarlı Arsa",
                "area_sqm": 620,
                "ada_no": "142",
                "parsel_no": "8",
                "zoning_status": "Konut İmarlı",
                "price": 3200000,
                "created_by": self.uid,
            }
        )
        self.assertEqual(land["listing_type"], "kat_karsiligi")
        self.assertEqual(land["ada_no"], "142")
        self.assertEqual(land["parsel_no"], "8")

        # Request with "İş Yeri" matches property added as "İşyeri"
        req = self.db.add_client_request(
            {
                "client_name": "Murat K.",
                "listing_type": "devren_kiralik",
                "property_type": "İş Yeri",
                "city": "Kütahya",
                "district": "Merkez",
                "max_price": 1000000,
                "created_by": self.uid,
            }
        )
        matches = self.db.find_matching_properties(req)
        self.assertEqual([m["id"] for m in matches], [shop["id"]])

        card_shop = format_property_card(shop, lang="tr")
        self.assertIn("DEVREN KİRALIK", card_shop)
        self.assertIn("Aidat: 1.500 TL", card_shop)
        self.assertIn("Kombi (Doğalgaz)", card_shop)

        card_land = format_property_card(land, lang="tr")
        self.assertIn("KAT KARŞILIĞI", card_land)
        self.assertIn("Ada/Parsel: 142/8", card_land)
        self.assertIn("Konut İmarlı", card_land)

        pack_de = generate_social_pack(shop, lang="de")
        self.assertIn("ABLÖSE MIETE", pack_de["instagram"])
        self.assertIn("Hausgeld", pack_de["instagram"])

    def test_fsbo_coordinate_ingest_bounds_and_property_carryover(self) -> None:
        lead, created = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-987654321/detay",
                "title": "Alipaşa Konumlu 3+1",
                "location_text": "Kütahya / Merkez / Alipaşa Mah.",
                "price": 4100000,
                "lat": 39.419955,
                "lng": 29.985732,
                "seller_type": "Sahibinden",
            }
        )
        self.assertTrue(created)
        self.assertAlmostEqual(float(lead["lat"]), 39.419955, places=5)
        self.assertAlmostEqual(float(lead["lng"]), 29.985732, places=5)

        # Out-of-Turkey coords should be ignored and not overwrite saved coords
        lead2, created2 = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-987654321/detay",
                "title": "Alipaşa Konumlu 3+1",
                "lat": 12.0,
                "lng": 99.0,
            }
        )
        self.assertFalse(created2)
        self.assertAlmostEqual(float(lead2["lat"]), 39.419955, places=5)
        self.assertAlmostEqual(float(lead2["lng"]), 29.985732, places=5)

        # Property creation preserves carried-over lat/lng
        prop = self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "FSBO'dan Aktarılan",
                "price": 4100000,
                "lat": lead2["lat"],
                "lng": lead2["lng"],
                "created_by": self.uid,
            }
        )
        self.assertAlmostEqual(float(prop["lat"]), 39.419955, places=5)
        self.assertAlmostEqual(float(prop["lng"]), 29.985732, places=5)

    def test_market_index_age_site_builder_amortization_and_http(self) -> None:
        from services.market_analytics import build_market_benchmarks, compute_market_index, evaluate_item_vs_market

        # Satılık daireler: yeni site içi vs eski standart + müteahhit + koordinat
        self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Park Evleri Site İçi 3+1",
                "rooms": "3+1",
                "net_sqm": 100,
                "price": 5000000,  # 50.000 TL/m2
                "building_age": "0 (Sıfır)",
                "features": "Site İçi, Kapalı Otopark, Havuz",
                "builder_name": "Çınar Yapı",
                "lat": 39.4201,
                "lng": 29.9851,
                "created_by": self.uid,
            }
        )
        self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Alipaşa Eski Standart 3+1",
                "rooms": "3+1",
                "net_sqm": 100,
                "price": 3000000,  # 30.000 TL/m2
                "building_age": "21-25",
                "features": "Balkon",
                "lat": 39.4212,
                "lng": 29.9862,
                "created_by": self.uid,
            }
        )
        # Aynı mahallede kiralık -> amortisman hesabı
        self.db.add_property(
            {
                "listing_type": "kiralik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Alipaşa Kiralık 3+1",
                "rooms": "3+1",
                "net_sqm": 100,
                "price": 20000,  # 200 TL/m2 -> 40.000 / (200*12) = 16.7 yıl
                "created_by": self.uid,
            }
        )

        idx = compute_market_index(self.db, listing_type="satilik", property_type="Daire")
        self.assertEqual(idx["summary"]["total_samples"], 2)
        self.assertEqual(idx["summary"]["median_m2"], 40000)
        self.assertGreater(idx["summary"]["site_premium_pct"], 50)
        self.assertEqual(idx["by_neighborhood"][0]["neighborhood"], "Alipaşa")
        self.assertAlmostEqual(idx["by_neighborhood"][0]["amort_years"], 16.7, places=1)
        self.assertEqual(len(idx["by_age"]), 2)
        self.assertEqual(idx["by_builder"][0]["builder_name"], "Çınar Yapı")
        self.assertEqual(len(idx["map_points"]), 2)

        bench = build_market_benchmarks(self.db)
        deal_eval = evaluate_item_vs_market(
            {"listing_type": "satilik", "property_type": "Daire", "neighborhood": "Alipaşa", "net_sqm": 100, "price": 3200000},
            bench,
        )
        self.assertIsNotNone(deal_eval)
        self.assertEqual(deal_eval["band"], "deal")

        # HTTP endpoint check
        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(config.settings, "ingest_api_key", "test-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (self.uid,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                port = srv.server_address[1]
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/market-index?uid={self.uid}&listing_type=satilik&property_type=Daire",
                    headers={"X-Api-Key": "test-key"},
                )
                with urllib.request.urlopen(req, timeout=5) as r:
                    payload = json.loads(r.read().decode("utf-8"))
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["summary"]["median_m2"], 40000)
                feat_keys = {f["key"] for f in payload.get("by_feature") or []}
                self.assertIn("in_site", feat_keys)
                self.assertIn("pool_sport", feat_keys)
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()

    def test_typo_resilient_hook_extractor_negations_and_ingest_http(self) -> None:
        from services.hook_extractor import extract_builder_name, extract_listing_hooks

        # 1. Rapid mobile typing with character swaps, repeated letters, dropped vowels & spaceless compounds
        noisy = extract_listing_hooks(
            {
                "title": "AİCL İHTYAÇDAN KELEPR Altınpark Konakları",
                "description": (
                    "Acilll borcdan satılık. Taks olur, pazrlik payı var. "
                    "Ebebeyn banyolu, yerdnisitma, asonsörlü, otapark mevcut, "
                    "sehirhastanesi karşısında masrafsz."
                ),
            }
        )
        keys = noisy["keys"]
        for expected_k in (
            "urgent",
            "swap",
            "negotiable",
            "parent_bath",
            "floor_heating",
            "elevator",
            "parking",
            "kutahya_hospital",
            "no_expense",
        ):
            self.assertIn(expected_k, keys, f"Missing hook: {expected_k}")
        self.assertEqual(noisy["builder_name"], "Altınpark Konakları")
        # Positive phrases should NOT trigger their negative twins
        self.assertNotIn("no_elevator", keys)
        self.assertNotIn("needs_renovation", keys)

        # 2. Negations must suppress false positives and activate risk signals instead
        neg = extract_listing_hooks(
            {
                "title": "Sahibinden 2+1 Daire",
                "description": (
                    "Takas olmaz tek fiyat. Asansor yok, iskan yok, "
                    "krediye uygun degil, tadilat ister."
                ),
            }
        )
        neg_keys = neg["keys"]
        self.assertNotIn("swap", neg_keys)
        self.assertNotIn("negotiable", neg_keys)
        self.assertNotIn("elevator", neg_keys)
        self.assertNotIn("credit_ok", neg_keys)
        self.assertNotIn("no_expense", neg_keys)
        self.assertIn("no_elevator", neg_keys)
        self.assertIn("no_credit", neg_keys)
        self.assertIn("needs_renovation", neg_keys)

        # Noise filter for builder extractor ("Yeni Sitesi" is generic -> ignored)
        self.assertEqual(extract_builder_name(["Yeni Sitesi Sahibinden Acil Satılık"]), "")

        # 3. Full HTTP ingest forwards description, lat/lng, age, site, builder -> swipe-cards focus filters match typos!
        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(config.settings, "ingest_api_key", "test-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (self.uid,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                port = srv.server_address[1]
                ingest_payload = {
                    "telegram_user_id": self.uid,
                    "items": [
                        {
                            "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-777001122/detay",
                            "title": "Zafertepe AİCL İHTYAÇTAN 3+1",
                            "price": 3600000,
                            "gross_sqm": 130,
                            "net_sqm": 110,
                            "location_text": "Kütahya / Merkez / Zafertepe Mah.",
                            "lat": 39.415,
                            "lng": 29.992,
                            "building_age": "0",
                            "in_site": 1,
                            "description": "Taks olur, Altınpark Konakları site içinde asonsörlü.",
                            "seller_type": "Sahibinden",
                        },
                        {
                            "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-777001123/detay",
                            "title": "Fatih 2+1 Standart",
                            "price": 2500000,
                            "gross_sqm": 95,
                            "location_text": "Kütahya / Merkez / Fatih Mah.",
                            "description": "Takas olmaz, pazarlik yok.",
                            "seller_type": "Sahibinden",
                        },
                        {
                            "url": "https://www.sahibinden.com/ilan/is-ilanlari-tamir-bakim-1358418433/detay",
                            "title": "İnternet Kurulumu Yapabilen Ekip",
                            "price": 0,
                            "seller_type": "Sahibinden",
                        },
                    ],
                }
                req_ing = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/fsbo-ingest",
                    data=json.dumps(ingest_payload).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Api-Key": "test-key"},
                    method="POST",
                )
                with urllib.request.urlopen(req_ing, timeout=5) as r:
                    res_ing = json.loads(r.read().decode("utf-8"))
                self.assertEqual(res_ing["added"], 2)

                # focus=takas catches "Taks olur" and excludes "Takas olmaz"
                with urllib.request.urlopen(
                    urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/swipe-cards?uid={self.uid}&focus=takas",
                        headers={"X-Api-Key": "test-key"},
                    ),
                    timeout=5,
                ) as r:
                    sw_swap = json.loads(r.read().decode("utf-8"))
                self.assertEqual(len(sw_swap["items"]), 1)
                card0 = sw_swap["items"][0]
                self.assertAlmostEqual(card0["lat"], 39.415, places=3)
                self.assertEqual(card0["builder_name"], "Altınpark Konakları")
                self.assertTrue(any(h["key"] == "urgent" for h in card0["hooks"]))
                self.assertNotIn("_hook_keys", card0)
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()

    def test_price_history_time_window_and_agency_archive(self) -> None:
        from datetime import datetime, timedelta
        from services.market_analytics import compute_market_index

        # 1. FSBO price drop tracking
        fsbo_row, created = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-888001/detay",
                "title": "Alipaşa 3+1 Satılık",
                "price": 4500000,
                "gross_sqm": 130,
                "net_sqm": 110,
                "location_text": "Kütahya / Merkez / Alipaşa Mah.",
                "seller_type": "Sahibinden",
            }
        )
        self.assertTrue(created)
        self.assertTrue(fsbo_row.get("price_updated_at"))

        # Price drops to 4.05M (-10%)
        fsbo_row2, created2 = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-888001/detay",
                "title": "Alipaşa 3+1 Satılık",
                "price": 4050000,
                "gross_sqm": 130,
                "net_sqm": 110,
                "location_text": "Kütahya / Merkez / Alipaşa Mah.",
                "seller_type": "Sahibinden",
            }
        )
        self.assertFalse(created2)
        hist = self.db.get_price_history("fsbo", fsbo_row2["id"])
        self.assertEqual([h["price"] for h in hist], [4500000, 4050000])
        cmap = self.db.get_price_change_map("fsbo", [fsbo_row2["id"]])
        self.assertEqual(cmap[fsbo_row2["id"]]["delta_pct"], -10)
        self.assertEqual(cmap[fsbo_row2["id"]]["prev_price"], 4500000)

        # 2. Portfolio price update tracking
        prop = self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Zafertepe",
                "title": "Portföy 3+1",
                "rooms": "3+1",
                "net_sqm": 100,
                "price": 4000000,
            }
        )
        self.db.update_property_field(prop["id"], "price", 3600000)
        pcmap = self.db.get_price_change_map("property", [prop["id"]])
        self.assertEqual(pcmap[prop["id"]]["delta_pct"], -10)

        # 3. Agency listing archived to emlak_ofisi (excluded from FSBO calls, included in Market Radar)
        ag_row, _ = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-888002/detay",
                "title": "Alipaşa Emlak Ofisinden 3+1",
                "price": 5000000,
                "gross_sqm": 120,
                "net_sqm": 100,
                "location_text": "Kütahya / Merkez / Alipaşa Mah.",
                "seller_type": "Emlak Ofisi / Firma",
            }
        )
        self.assertEqual(ag_row["status"], "emlak_ofisi")
        fsbo_open = self.db.list_fsbo_leads(status="yeni", exclude_agency=True, limit=50)
        self.assertFalse(any(x["id"] == ag_row["id"] for x in fsbo_open))

        # 4. Stale listing (120 days old) excluded when days=30, included when days=0
        stale_row, _ = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-888003/detay",
                "title": "Eski Tarihli Alipaşa Daire",
                "price": 1500000,
                "gross_sqm": 120,
                "net_sqm": 100,
                "location_text": "Kütahya / Merkez / Alipaşa Mah.",
                "seller_type": "Sahibinden",
            }
        )
        old_iso = (datetime.now() - timedelta(days=120)).isoformat(timespec="seconds")
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE fsbo_leads SET price_updated_at = ?, created_at = ? WHERE id = ?",
                (old_iso, old_iso, stale_row["id"]),
            )

        idx_30 = compute_market_index(self.db, listing_type="satilik", property_type="Daire", days=30)
        idx_all = compute_market_index(self.db, listing_type="satilik", property_type="Daire", days=0)
        idx_ag = compute_market_index(
            self.db, listing_type="satilik", property_type="Daire", days=30, source_filter="agency"
        )
        self.assertEqual(idx_30["summary"]["total_samples"], 3)
        self.assertEqual(idx_all["summary"]["total_samples"], 4)
        self.assertEqual(
            idx_30["summary"]["source_counts"],
            {"fsbo": 1, "agency": 1, "builder": 0, "bank": 0, "portfolio": 1},
        )
        self.assertEqual(idx_ag["summary"]["total_samples"], 1)
        self.assertEqual(idx_ag["summary"]["median_m2"], 50000)

    def test_rapid_valuation_radius_fallback_and_harita_http(self) -> None:
        from services.market_analytics import valuate_property

        # 3 nearby Alipaşa comps (~35k, 40k, 45k TL/m2) + 1 rental comp (200 TL/m2) + 1 far away comp
        samples = [
            ("890001", "Alipaşa 1", 3500000, 100, "Kütahya / Merkez / Alipaşa Mah.", 39.4200, 29.9800, "Sahibinden"),
            ("890002", "Alipaşa 2", 4000000, 100, "Kütahya / Merkez / Alipaşa Mah.", 39.4210, 29.9810, "Emlak Ofisi / Firma"),
            ("890003", "Alipaşa 3", 4500000, 100, "Kütahya / Merkez / Alipaşa Mah.", 39.4220, 29.9820, "Sahibinden"),
            ("890004", "Alipaşa Kiralık", 20000, 100, "Kütahya / Merkez / Alipaşa Mah.", 39.4205, 29.9805, "Sahibinden"),
            ("890005", "Uzak Bölücek", 8000000, 100, "Kütahya / Merkez / Bölücek Mah.", 39.4700, 29.9300, "Sahibinden"),
        ]
        for eid, title, price, sqm, loc, lat, lng, stype in samples:
            self.db.upsert_fsbo_ingest(
                {
                    "url": f"https://www.sahibinden.com/ilan/emlak-konut-{'kiralik' if price < 100000 else 'satilik'}-{eid}/detay",
                    "title": title,
                    "price": price,
                    "net_sqm": sqm,
                    "location_text": loc,
                    "lat": lat,
                    "lng": lng,
                    "seller_type": stype,
                }
            )

        res = valuate_property(
            self.db,
            lat=39.4208,
            lng=29.9808,
            radius_m=500,
            listing_type="satilik",
            property_type="Daire",
            sqm=110,
            days=90,
        )
        self.assertTrue(res["has_estimate"])
        self.assertEqual(res["scope"], "radius")
        self.assertEqual(res["sample_count"], 3)
        self.assertEqual(res["estimate"]["m2_median"], 40000)
        self.assertEqual(res["estimate"]["fair_price"], 4400000)
        self.assertEqual(res["estimate"]["est_rent"], 22000)
        self.assertGreater(res["estimate"]["amort_years"], 10.0)
        self.assertEqual(res["source_counts"]["fsbo"], 2)
        self.assertEqual(res["source_counts"]["agency"], 1)

        # HTTP check: /harita, /harita-manifest.json, /api/valuate
        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(config.settings, "ingest_api_key", "test-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (self.uid,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                port = srv.server_address[1]
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/harita", timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    self.assertIn("HIZLI DEĞERLEME", r.read().decode("utf-8"))
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/harita-manifest.json", timeout=5) as r:
                    man = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(man["start_url"], "/harita")
                req_v = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/valuate?lat=39.4208&lng=29.9808&radius_m=500&sqm=110",
                    headers={"X-Api-Key": "test-key"},
                )
                with urllib.request.urlopen(req_v, timeout=5) as r:
                    vdata = json.loads(r.read().decode("utf-8"))
                self.assertTrue(vdata["ok"])
                self.assertEqual(vdata["estimate"]["fair_price"], 4400000)
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()




