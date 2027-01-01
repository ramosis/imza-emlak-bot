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

    def test_walking_isochrone_polygon_and_inflation_adjustment(self):
        from datetime import datetime, timedelta
        from services.market_analytics import valuate_property

        old_date = (datetime.now() - timedelta(days=182)).isoformat(timespec="seconds")
        # 2 ilan poligonun içinde (6 ay eski), 1 ilan kuş uçuşu yakın ama poligon dışında!
        with self.db.connect() as conn:
            for idx, (lat, lng, price) in enumerate(
                [
                    (39.4205, 29.9805, 2_000_000),
                    (39.4208, 29.9808, 2_200_000),
                    (39.4250, 29.9850, 5_000_000),  # poligon dışı pahalı ilan
                ],
                start=1,
            ):
                conn.execute(
                    """
                    INSERT INTO fsbo_leads (
                        title, owner_name, district, neighborhood, neighborhood_std, property_type,
                        price, price_updated_at, gross_sqm, net_sqm, lat, lng,
                        listing_url, status, created_at
                    ) VALUES (?, 'Mal Sahibi', ?, ?, ?, 'Daire', ?, ?, 110, 100, ?, ?, ?, 'yeni', ?)
                    """,
                    (
                        f"Satılık Daire {idx}",
                        "Merkez / Alipaşa Mah.",
                        "Alipaşa",
                        "Alipaşa",
                        price,
                        old_date,
                        lat,
                        lng,
                        f"https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-9900000{idx}/detay",
                        old_date,
                    ),
                )

        # Küçük yürüyüş poligonu (sadece ilk 2 ilanı kapsar)
        poly = {
            "type": "Polygon",
            "coordinates": [[
                [29.9790, 39.4190],
                [29.9820, 39.4190],
                [29.9820, 39.4220],
                [29.9790, 39.4220],
                [29.9790, 39.4190],
            ]],
        }
        res_raw = valuate_property(
            self.db,
            lat=39.4200,
            lng=29.9800,
            radius_m=200,
            listing_type="satilik",
            property_type="Daire",
            sqm=100,
            days=0,
            strict_radius=True,
            distance_mode="walking",
            inflation_monthly_pct=0.0,
            isochrone_override=poly,
        )
        self.assertTrue(res_raw["has_estimate"])
        self.assertEqual(res_raw["distance_mode"], "walking")
        self.assertEqual(res_raw["sample_count"], 2)  # 3. ilan poligon dışında elendi!
        self.assertEqual(res_raw["estimate"]["m2_median"], 21_000)

        # Aynı sorgu aylık %3 enflasyon muhasebesiyle (~6 ay -> ~+%19.4)
        res_infl = valuate_property(
            self.db,
            lat=39.4200,
            lng=29.9800,
            radius_m=200,
            listing_type="satilik",
            property_type="Daire",
            sqm=100,
            days=0,
            strict_radius=True,
            distance_mode="walking",
            inflation_monthly_pct=3.0,
            isochrone_override=poly,
        )
        self.assertEqual(res_infl["inflation_adjusted_count"], 2)
        self.assertGreater(res_infl["estimate"]["m2_median"], 24_500)
        self.assertEqual(res_infl["comparables"][0]["raw_price"] in (2_000_000, 2_200_000), True)
        self.assertGreater(res_infl["comparables"][0]["inflation_adj_pct"], 15)

    def test_land_valuation_donum_zoning_deed_and_heatmap_nb_cells(self):
        from datetime import datetime
        from services.market_analytics import valuate_property

        now = datetime.now().isoformat(timespec="seconds")
        with self.db.connect() as conn:
            # 1) Tarla (düşük TL/m²: 200 TL/m² -> eskiden <4000 TL/m² filtresi eliyordu!)
            conn.execute(
                """
                INSERT INTO fsbo_leads (
                    title, owner_name, district, neighborhood, neighborhood_std, property_type,
                    price, price_updated_at, gross_sqm, net_sqm, lat, lng,
                    description, listing_url, seller_type, status, created_at
                ) VALUES (?, 'Köy Sahibi', ?, ?, ?, 'Tarla', ?, ?, 5000, 5000, 39.4240, 29.9840, ?, ?, 'Sahibinden', 'yeni', ?)
                """,
                (
                    "Alipaşa Yakını 5 Dönüm Müstakil Tarla",
                    "Merkez / Alipaşa Mah.",
                    "Alipaşa",
                    "Alipaşa",
                    1_000_000,
                    now,
                    "Müstakil tapu kadastro yolu var imarsız tarla",
                    "https://www.sahibinden.com/ilan/emlak-arsa-satilik-tarla-88000001/detay",
                    now,
                ),
            )
            # 2) İmarlı Arsa (küçük m² bandı, farklı imar)
            conn.execute(
                """
                INSERT INTO fsbo_leads (
                    title, owner_name, district, neighborhood, neighborhood_std, property_type,
                    price, price_updated_at, gross_sqm, net_sqm, lat, lng,
                    description, listing_url, seller_type, status, created_at
                ) VALUES (?, 'Arsa Sahibi', ?, ?, ?, 'Arsa', ?, ?, 400, 400, 39.4235, 29.9835, ?, ?, 'Sahibinden', 'yeni', ?)
                """,
                (
                    "Alipaşa Konut İmarlı Arsa",
                    "Merkez / Alipaşa Mah.",
                    "Alipaşa",
                    "Alipaşa",
                    2_400_000,
                    now,
                    "Tek tapu müstakil konut imarlı arsa",
                    "https://www.sahibinden.com/ilan/emlak-arsa-satilik-arsa-88000002/detay",
                    now,
                ),
            )
            # 3) Hisseli Tarla
            conn.execute(
                """
                INSERT INTO fsbo_leads (
                    title, owner_name, district, neighborhood, neighborhood_std, property_type,
                    price, price_updated_at, gross_sqm, net_sqm, lat, lng,
                    description, listing_url, seller_type, status, created_at
                ) VALUES (?, 'Hissedar', ?, ?, ?, 'Tarla', ?, ?, 6000, 6000, 39.4210, 29.9860, ?, ?, 'Emlak Ofisi', 'emlak_ofisi', ?)
                """,
                (
                    "Cumhuriyet Tarla Hisseli",
                    "Merkez / Cumhuriyet Mah.",
                    "Cumhuriyet",
                    "Cumhuriyet",
                    600_000,
                    now,
                    "Hisseli tapu tarla",
                    "https://www.sahibinden.com/ilan/emlak-arsa-satilik-tarla-88000003/detay",
                    now,
                ),
            )
            # 4) Satılık + Kiralık konut (amortisman & nb_cells katmanları için)
            for idx, (lt_slug, price) in enumerate([("satilik", 3_000_000), ("kiralik", 15_000), ("kiralik", 15_000)], start=1):
                conn.execute(
                    """
                    INSERT INTO fsbo_leads (
                        title, owner_name, district, neighborhood, neighborhood_std, property_type,
                        price, price_updated_at, gross_sqm, net_sqm, lat, lng,
                        listing_url, seller_type, status, created_at
                    ) VALUES (?, 'Ev Sahibi', ?, ?, ?, 'Daire', ?, ?, 110, 100, 39.4235, 29.9835, ?, 'Sahibinden', 'yeni', ?)
                    """,
                    (
                        f"{lt_slug.title()} Alipaşa Daire {idx}",
                        "Merkez / Alipaşa Mah.",
                        "Alipaşa",
                        "Alipaşa",
                        price,
                        now,
                        f"https://www.sahibinden.com/ilan/emlak-konut-{lt_slug}-daire-8800001{idx}/detay",
                        now,
                    ),
                )

        # Arsa/Tarla filtresi: tüm arsa+tarlalar içinden sadece 2-10 Dönüm + Müstakil + İmarsız seç -> yalnızca 1. tarla gelmeli (200 TL/m², 200.000 TL/dönüm)
        res_tarla = valuate_property(
            self.db,
            listing_type="satilik",
            property_category="arsa",
            property_type="tumu",
            sqm=5000,
            days=0,
            area_band="2000-10000",
            land_zoning="imarsiz",
            land_deed="mustakil",
        )
        self.assertTrue(res_tarla["has_estimate"])
        self.assertTrue(res_tarla["is_land"])
        self.assertEqual(res_tarla["sample_count"], 1)
        self.assertEqual(res_tarla["estimate"]["m2_median"], 200)
        self.assertEqual(res_tarla["estimate"]["donum_median"], 200_000)
        self.assertEqual(res_tarla["comparables"][0]["land_zoning"], "imarsiz")
        self.assertEqual(res_tarla["comparables"][0]["land_deed"], "mustakil")

        # Konut nb_cells katmanı: Alipaşa için amortisman (30.000 / (150*12) = 16.7 yıl) & fsbo_count dolmalı
        res_konut = valuate_property(
            self.db,
            lat=39.4235,
            lng=29.9835,
            listing_type="satilik",
            property_category="konut",
            property_type="Daire",
            sqm=100,
            days=0,
        )
        self.assertTrue(res_konut["has_estimate"])
        self.assertFalse(res_konut["is_land"])
        alipasa_cells = [c for c in res_konut["nb_cells"] if c["neighborhood"] == "Alipaşa"]
        self.assertEqual(len(alipasa_cells), 1)
        self.assertGreater(alipasa_cells[0]["amort_years"], 10.0)
        self.assertEqual(alipasa_cells[0]["fsbo_count"], 1)
        self.assertGreater(res_konut["all_map_points"][0]["amort_years"], 10.0)

    def test_local_walk_network_barrier_and_real_kutahya_graph(self):
        from datetime import datetime
        from services.market_analytics import valuate_property
        from services.walk_network import WalkGraph, get_kutahya_walk_graph

        # 1) Yapay sokak bariyeri testi:
        # Hedef (0): (39.4200, 29.9800)
        # Doğu emsali (A): aynı sokakta 120 m -> (39.4200, 29.9814) => yürüyerek ~120 m (DAHİL)
        # Kuzey emsali (B): kuş uçuşu ~100 m ama aradaki bariyer yüzünden sokak yolu 600 m dolanıyor => HARİÇ!
        synth_graph = WalkGraph(
            {
                "bbox": [39.415, 29.975, 39.425, 29.985],
                "nodes": [
                    [39.4200, 29.9800],  # 0: origin
                    [39.4200, 29.9814],  # 1: 120m east (direct road)
                    [39.4175, 29.9800],  # 2: 280m south detour
                    [39.4175, 29.9830],  # 3: detour east
                    [39.4209, 29.9800],  # 4: 100m north (reached only via south-east loop = ~900m!)
                ],
                "edges": [
                    [0, 1, 120],
                    [0, 2, 280],
                    [2, 3, 260],
                    [3, 4, 460],
                ],
            }
        )
        now = datetime.now().isoformat(timespec="seconds")
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO fsbo_leads (
                    title, owner_name, district, neighborhood, neighborhood_std, property_type,
                    price, price_updated_at, gross_sqm, net_sqm, lat, lng,
                    listing_url, seller_type, status, created_at
                ) VALUES (?, 'Sahibi A', 'Merkez / Alipaşa Mah.', 'Alipaşa', 'Alipaşa', 'Daire',
                          2500000, ?, 110, 100, 39.4200, 29.9814,
                          'https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-77000001/detay', 'Sahibinden', 'yeni', ?)
                """,
                ("Doğudaki Daire (Aynı Cadde 120m)", now, now),
            )
            conn.execute(
                """
                INSERT INTO fsbo_leads (
                    title, owner_name, district, neighborhood, neighborhood_std, property_type,
                    price, price_updated_at, gross_sqm, net_sqm, lat, lng,
                    listing_url, seller_type, status, created_at
                ) VALUES (?, 'Sahibi B', 'Merkez / Alipaşa Mah.', 'Alipaşa', 'Alipaşa', 'Daire',
                          6000000, ?, 110, 100, 39.4209, 29.9800,
                          'https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-77000002/detay', 'Sahibinden', 'yeni', ?)
                """,
                ("Kuzeydeki Daire (Kuş Uçuşu 100m ama Bariyer Ötesi)", now, now),
            )

        res_walk = valuate_property(
            self.db,
            lat=39.4200,
            lng=29.9800,
            radius_m=200,
            listing_type="satilik",
            property_category="konut",
            property_type="Daire",
            sqm=100,
            days=0,
            strict_radius=True,
            distance_mode="local_walking",
            walk_graph_override=synth_graph,
        )
        self.assertTrue(res_walk["has_estimate"])
        self.assertEqual(res_walk["distance_mode"], "local_walking")
        self.assertEqual(res_walk["sample_count"], 1)  # Sadece doğudaki daire; bariyer ötesi B elendi!
        self.assertEqual(res_walk["estimate"]["m2_median"], 25_000)
        self.assertIsNotNone(res_walk["isochrone_geojson"])
        self.assertGreaterEqual(len(res_walk["walk_segments"]), 1)
        self.assertTrue(res_walk["comparables"][0]["distance_is_walk"])

        # Fallback durumunda da (ör. r=100m içi 0 emsal -> Alipaşa) gerçek yürüyüş mesafesi (yürüyüş >= kuş uçuşu) korunmalı
        res_fallback = valuate_property(
            self.db,
            lat=39.4200,
            lng=29.9800,
            radius_m=100,
            listing_type="satilik",
            property_category="konut",
            property_type="Daire",
            sqm=100,
            days=0,
            strict_radius=False,
            distance_mode="local_walking",
            walk_graph_override=synth_graph,
        )
        self.assertIn(res_fallback["scope"], ("neighborhood", "expanded_radius", "city"))
        comp_a = [c for c in res_fallback["comparables"] if "Doğudaki" in c["title"]][0]
        self.assertTrue(comp_a["distance_is_walk"])
        self.assertGreaterEqual(comp_a["distance_m"], 115)

        # 2) Gerçek Kütahya Merkez OSM sokak ağı testi (assets/kutahya_walk_graph.json.gz)
        real_wg = get_kutahya_walk_graph()
        self.assertIsNotNone(real_wg)
        max_w = max(w for nbrs in real_wg.adj for _, w in nbrs)
        self.assertLessEqual(max_w, 50)
        z = real_wg.compute_walk_zone(
            39.4226,
            29.9897,
            300,
            targets=[(89, 39.423339, 29.987644)],
            measure_dist_m=1000,
        )
        self.assertTrue(z["in_coverage"])
        self.assertGreater(z["reached_nodes"], 50)
        self.assertEqual(z["isochrone"]["type"], "Polygon")
        self.assertGreater(len(z["segments"]), 20)
        # Atatürk Bulvarı karşı taraf geçidi sayesinde 195m karşıdaki nokta 300m içinde ölçülmeli
        self.assertIn(89, z["distances"])
        self.assertLess(z["distances"][89], 300)
        # Çeper yerleşimler (Yoncalı, Hacıazizler, OSB) kapsamda olmalı
        for clat, clng in [(39.495, 29.835), (39.370, 30.038), (39.3876, 30.1220)]:
            zc = real_wg.compute_walk_zone(clat, clng, 400)
            self.assertTrue(zc["in_coverage"])

    def test_poi_archive_nearby_walk_and_http_endpoint(self):
        import asyncio
        import json
        import urllib.request
        from unittest.mock import patch
        import config
        from services import ingest_server
        from services.market_analytics import valuate_property
        from services.poi_service import find_nearby_pois, load_pois

        pois = load_pois()
        self.assertGreaterEqual(len(pois), 400)
        cats = {p["cat"] for p in pois}
        for req_cat in ("okul", "cami", "eczane", "market", "park"):
            self.assertIn(req_cat, cats)

        near = find_nearby_pois(39.4226, 29.9897)
        by_cat = {p["cat"]: p for p in near}
        self.assertIn("okul", by_cat)
        self.assertIn("cami", by_cat)
        self.assertTrue(by_cat["cami"]["distance_is_walk"])
        self.assertLess(by_cat["cami"]["distance_m"], 400)

        res_val = valuate_property(
            self.db,
            lat=39.4226,
            lng=29.9897,
            radius_m=300,
            distance_mode="local_walking",
            days=0,
        )
        self.assertGreaterEqual(len(res_val.get("nearby_pois") or []), 4)

        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(config.settings, "ingest_api_key", "poi-test-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (100,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                port = srv.server_address[1]
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/pois?cats=okul,cami",
                    headers={"X-Api-Key": "poi-test-key"},
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    self.assertEqual(resp.status, 200)
                    data = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertGreater(data["count"], 100)
                self.assertTrue(all(p["cat"] in ("okul", "cami") for p in data["pois"]))
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()

    def test_contacts_agency_separated_from_fsbo_and_action_syncs_role(self):
        # 2 Emlak Ofisi ilanı (aynı numara) + 2 gerçek Sahibinden FSBO ilanı (farklı numara)
        for i in (1, 2):
            self.db.upsert_fsbo_ingest(
                {
                    "url": f"https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-4400000{i}/detay",
                    "title": f"Ofis İlanı {i}",
                    "district": "Merkez / Servi Mah.",
                    "price": 3_000_000 + i * 100_000,
                    "advertiser_name": "Örnek Gayrimenkul",
                    "advertiser_phone": "0533 999 00 11",
                    "seller_type": "Emlak Ofisinden",
                }
            )
            self.db.upsert_fsbo_ingest(
                {
                    "url": f"https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-5500000{i}/detay",
                    "title": f"Sahibinden İlanı {i}",
                    "district": "Merkez / Alipaşa Mah.",
                    "price": 2_500_000,
                    "advertiser_name": "Ahmet Kaya",
                    "advertiser_phone": "0532 888 77 66",
                    "seller_type": "Sahibinden",
                }
            )

        res_all = self.db.list_contacts(user_id=100)
        by_phone = {x["phone_norm"]: x for x in res_all["items"]}
        self.assertEqual(by_phone["5339990011"]["role_tag"], "agency")
        self.assertEqual(by_phone["5339990011"]["fsbo_count"], 0)
        self.assertEqual(by_phone["5339990011"]["agency_count"], 2)
        self.assertEqual(by_phone["5328887766"]["role_tag"], "fsbo")
        self.assertEqual(by_phone["5328887766"]["fsbo_count"], 2)
        self.assertEqual(by_phone["5328887766"]["agency_count"], 0)

        # 'fsbo' filtresi sadece gerçek FSBO'yu döndürmeli, emlakçıyı karıştırmamalı
        res_fsbo = self.db.list_contacts(role_filter="fsbo", user_id=100)
        self.assertEqual([x["phone_norm"] for x in res_fsbo["items"]], ["5328887766"])

        # 'agency' filtresi sadece emlakçıyı döndürmeli
        res_ag = self.db.list_contacts(role_filter="agency", user_id=100)
        self.assertEqual([x["phone_norm"] for x in res_ag["items"]], ["5339990011"])

        # Çoklu İlan (only_multi) sadece gerçek çoklu FSBO kişisini saymalı (1 kişi)
        res_multi = self.db.list_contacts(only_multi=True, user_id=100)
        self.assertEqual(res_multi["summary"]["multi_listing"], 1)
        self.assertEqual([x["phone_norm"] for x in res_multi["items"]], ["5328887766"])

        # Telegram üzerinden update_fsbo_lead_action ile emlak_ofisi yapılınca contacts.role_tag güncellenmeli
        lead3, _ = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-66000001/detay",
                "title": "Başka Daire",
                "district": "Merkez / Meydan Mah.",
                "price": 2_200_000,
                "advertiser_name": "Bireysel Görünümlü Ofis",
                "advertiser_phone": "0544 123 45 67",
                "seller_type": "Sahibinden",
            }
        )
        self.db.update_fsbo_lead_action(lead3["id"], "emlak_ofisi", "", assigned_to=100)
        c3 = self.db.get_contact_detail_by_phone("5441234567", user_id=100)["contact"]
        self.assertEqual(c3["role_tag"], "agency")

    def test_net_gross_sqm_normalization_and_http_filters(self):
        import asyncio
        import json
        import urllib.request
        from datetime import datetime
        from unittest.mock import patch
        import config
        from services import ingest_server
        from services.market_analytics import compute_market_index, extract_sqm_info, valuate_property

        # 1) extract_sqm_info birim davranışları
        self.assertEqual(extract_sqm_info({"net_sqm": 100, "gross_sqm": 120}, "net", "Daire"), (100, "net"))
        self.assertEqual(extract_sqm_info({"net_sqm": 0, "gross_sqm": 120}, "net", "Daire"), (105, "est_net"))
        self.assertEqual(extract_sqm_info({"net_sqm": 100, "gross_sqm": 0}, "gross", "Daire"), (114, "est_gross"))
        self.assertEqual(extract_sqm_info({"net_sqm": 0, "gross_sqm": 100}, "net", "Dükkan & Mağaza"), (100, "gross"))
        self.assertEqual(extract_sqm_info({"area_sqm": 0, "gross_sqm": 5000, "net_sqm": 0}, "net", "Tarla"), (5000, "land"))

        now = datetime.now().isoformat(timespec="seconds")
        with self.db.connect() as conn:
            # Tam Net + Brüt bilinen daire (3.000.000 / 100 = 30.000 Net, / 120 = 25.000 Brüt)
            conn.execute(
                """
                INSERT INTO fsbo_leads (
                    title, owner_name, district, neighborhood, neighborhood_std, property_type,
                    price, price_updated_at, gross_sqm, net_sqm, lat, lng,
                    listing_url, seller_type, status, created_at
                ) VALUES (?, 'Sahibi 1', 'Merkez / Alipaşa Mah.', 'Alipaşa', 'Alipaşa', 'Daire',
                          3000000, ?, 120, 100, 39.4220, 29.9820,
                          'https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-70000001/detay', 'Sahibinden', 'yeni', ?)
                """,
                ("Net Belli Daire", now, now),
            )
            # Sadece Brüt bilinen daire (120 Brüt -> Net'te 105*30.000=3.150.000 => tam 30.000 Net TL/m², Brüt'te 26.250 TL/m²)
            conn.execute(
                """
                INSERT INTO fsbo_leads (
                    title, owner_name, district, neighborhood, neighborhood_std, property_type,
                    price, price_updated_at, gross_sqm, net_sqm, lat, lng,
                    listing_url, seller_type, status, created_at
                ) VALUES (?, 'Sahibi 2', 'Merkez / Alipaşa Mah.', 'Alipaşa', 'Alipaşa', 'Daire',
                          3150000, ?, 120, 0, 39.4221, 29.9821,
                          'https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-70000002/detay', 'Sahibinden', 'yeni', ?)
                """,
                ("Sadece Brüt Daire", now, now),
            )

        self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Portföy Küçük Daire",
                "rooms": "2+1",
                "gross_sqm": 115,
                "net_sqm": 95,
                "price": 2_850_000,
                "created_by": 100,
            }
        )

        # valuate_property Net vs Brüt modları
        val_net = valuate_property(
            self.db, neighborhood="Alipaşa", listing_type="satilik", property_type="Daire",
            sqm=100, days=0, sqm_mode="net",
        )
        self.assertEqual(val_net["sqm_mode"], "net")
        self.assertEqual(val_net["estimate"]["m2_median"], 30_000)
        self.assertEqual(val_net["sqm_summary"]["est_count"], 1)
        kinds = {c["title"]: c["sqm_kind"] for c in val_net["comparables"]}
        self.assertEqual(kinds["Sadece Brüt Daire"], "est_net")

        val_gross = valuate_property(
            self.db, neighborhood="Alipaşa", listing_type="satilik", property_type="Daire",
            sqm=120, days=0, sqm_mode="gross",
        )
        self.assertEqual(val_gross["sqm_mode"], "gross")
        self.assertLess(val_gross["estimate"]["m2_median"], 26_500)

        idx_net = compute_market_index(self.db, listing_type="satilik", property_type="Daire", sqm_mode="net")
        self.assertEqual(idx_net["filters"]["sqm_mode"], "net")
        self.assertEqual(idx_net["summary"]["sqm_summary"]["est_converted"], 1)

        # HTTP endpoint m² filtreleri & valuate sqm_mode aktarımı
        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(config.settings, "ingest_api_key", "sqm-test-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (100,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                port = srv.server_address[1]
                hdr = {"X-Api-Key": "sqm-test-key"}

                # FSBO min_sqm=102 Net: Net 100 elenir, Brüt 120 (est_net=105) geçer!
                with urllib.request.urlopen(
                    urllib.request.Request(f"http://127.0.0.1:{port}/api/swipe-cards?uid=100&min_sqm=102&sqm_mode=net", headers=hdr),
                    timeout=10,
                ) as r1:
                    d1 = json.loads(r1.read().decode("utf-8"))
                self.assertEqual([x["title"] for x in d1["items"]], ["Sadece Brüt Daire"])

                # FSBO min_sqm=118 Brüt: ikisi de 120 Brüt olduğundan ikisi de gelir!
                with urllib.request.urlopen(
                    urllib.request.Request(f"http://127.0.0.1:{port}/api/swipe-cards?uid=100&min_sqm=118&sqm_mode=gross", headers=hdr),
                    timeout=10,
                ) as r2:
                    d2 = json.loads(r2.read().decode("utf-8"))
                self.assertEqual(len(d2["items"]), 2)

                # Portföy min_sqm=100 Net (95 net -> 0 sonuç), min_sqm=100 Brüt (115 brüt -> 1 sonuç)
                with urllib.request.urlopen(
                    urllib.request.Request(f"http://127.0.0.1:{port}/api/listings?uid=100&min_sqm=100&sqm_mode=net", headers=hdr),
                    timeout=10,
                ) as r3:
                    d3 = json.loads(r3.read().decode("utf-8"))
                self.assertEqual(len(d3["items"]), 0)

                with urllib.request.urlopen(
                    urllib.request.Request(f"http://127.0.0.1:{port}/api/listings?uid=100&min_sqm=100&sqm_mode=gross", headers=hdr),
                    timeout=10,
                ) as r4:
                    d4 = json.loads(r4.read().decode("utf-8"))
                self.assertEqual(len(d4["items"]), 1)

                # /api/valuate sqm_mode=gross forward kontrolü
                with urllib.request.urlopen(
                    urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/valuate?uid=100&neighborhood=Alipa%C5%9Fa&property_type=Daire&sqm=120&days=0&sqm_mode=gross",
                        headers=hdr,
                    ),
                    timeout=10,
                ) as r5:
                    d5 = json.loads(r5.read().decode("utf-8"))
                self.assertEqual(d5["sqm_mode"], "gross")
                self.assertLess(d5["estimate"]["m2_median"], 26_500)

                # /app ve bölünmüş /js/*.js statik dosyaları servis edilmeli
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/app", timeout=10) as ra:
                    self.assertEqual(ra.status, 200)
                    self.assertIn('/js/core.js', ra.read().decode("utf-8"))
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/js/contacts.js", timeout=10) as rj:
                    self.assertEqual(rj.status, 200)
                    self.assertIn("loadContacts", rj.read().decode("utf-8"))
                # /harita ve bölünmüş /js/map_*.js statik dosyaları servis edilmeli
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/harita", timeout=10) as rh:
                    self.assertEqual(rh.status, 200)
                    h_txt = rh.read().decode("utf-8")
                    self.assertIn("/js/map_core.js", h_txt)
                    self.assertIn("/js/map_valuation.js", h_txt)
                for mf, marker in (
                    ("map_core.js", "setTargetPoint"),
                    ("map_walk.js", "animateWalkStreets"),
                    ("map_layers.js", "renderHeatLayer"),
                    ("map_pois.js", "renderPoiMarkers"),
                    ("map_valuation.js", "runValuation"),
                ):
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/js/{mf}", timeout=10) as rmj:
                        self.assertEqual(rmj.status, 200)
                        self.assertIn(marker, rmj.read().decode("utf-8"))
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()

    def test_land_detail_fields_ingest_missing_and_valuation(self) -> None:
        import asyncio
        import json
        import urllib.request
        from unittest.mock import patch

        import config
        from services import ingest_server
        from services.market.sqm_and_rows import _land_flags
        from services.market_analytics import valuate_property
        from services.normalizer import get_fsbo_missing_bits

        url = "https://www.sahibinden.com/ilan/emlak-arsa-satilik-konut-imarli-90000001/detay"
        # 1. Liste sayfasından eksik Arsa kaydı (imar/tapu/ada/parsel yok)
        row_init, created = self.db.upsert_fsbo_ingest(
            {
                "url": url,
                "portal": "sahibinden",
                "external_id": "90000001",
                "title": "Satılık Arsa Kütahya Merkez",
                "price": 1_500_000,
                "gross_sqm": 500,
                "location_text": "Kütahya / Merkez / Akkent Mah.",
                "seller_type": "Sahibinden",
                "advertiser_phone": "0532 555 11 22",
                "photo_url": "https://i0.shbdn.com/photos/12/34/56/x5_90000001.jpg",
            }
        )
        self.assertTrue(created)
        self.assertEqual(row_init["property_type"], "Arsa")
        miss_fsbo = get_fsbo_missing_bits(row_init)
        self.assertIn("İmar/Tapu", miss_fsbo)
        self.assertNotIn("Detay", miss_fsbo)

        miss_agency = self.db.get_agency_missing_bits({**row_init, "status": "emlak_ofisi"})
        self.assertIn("imar/tapu", miss_agency)
        self.assertNotIn("net m²", miss_agency)
        self.assertNotIn("yaş", miss_agency)

        # 2. Detay sayfasından İmar/Emsal/Gabari/Tapu/Ada/Parsel tamamlama + Belirtilmemiş temizliği
        batch_res = self.db.upsert_fsbo_batch(
            [
                {
                    "url": url,
                    "external_id": "90000001",
                    "zoning_status": "Konut",
                    "kaks_emsal": "1.50",
                    "gabari": "Belirtilmemiş",
                    "deed_status": "Müstakil Tapulu",
                    "ada_no": "123",
                    "parsel_no": "4",
                    "description": "Köşe parsel",
                    "lat": 39.4465,
                    "lng": 29.9640,
                }
            ]
        )
        self.assertEqual(len(batch_res["updated_items"]), 1)
        upd = batch_res["updated_items"][0]
        self.assertEqual(upd["zoning_status"], "Konut")
        self.assertEqual(upd["kaks_emsal"], "1.50")
        self.assertEqual(upd["gabari"], "")
        self.assertEqual(upd["deed_status"], "Müstakil Tapulu")
        self.assertEqual(upd["ada_no"], "123")
        self.assertEqual(upd["parsel_no"], "4")
        self.assertEqual(get_fsbo_missing_bits(upd), [])
        self.assertEqual(self.db.get_agency_missing_bits({**upd, "status": "emlak_ofisi"}), [])

        # Tekrar aynı veri gelirse updated değil skipped olmalı
        batch_dup = self.db.upsert_fsbo_batch(
            [
                {
                    "url": url,
                    "external_id": "90000001",
                    "zoning_status": "Konut",
                    "kaks_emsal": "1.50",
                    "deed_status": "Müstakil Tapulu",
                    "ada_no": "123",
                    "parsel_no": "4",
                }
            ]
        )
        self.assertEqual(len(batch_dup["updated_items"]), 0)
        self.assertEqual(batch_dup["skipped"], 1)

        # 3. _land_flags yapılandırılmış Sahibinden değerlerini tanımalı
        self.assertEqual(_land_flags({"zoning_status": "Konut", "deed_status": "Müstakil Tapulu"}, "Arsa"), ("imarli", "mustakil"))
        self.assertEqual(_land_flags({"zoning_status": "Ticari + Konut", "deed_status": "Hisseli Tapu"}, "Arsa"), ("ticari", "hisseli"))
        self.assertEqual(_land_flags({"zoning_status": "Tarla", "deed_status": "Müstakil Tapulu"}, "Tarla"), ("imarsiz", "mustakil"))
        self.assertEqual(_land_flags({"zoning_status": "Sanayi"}, "Arsa"), ("sanayi", ""))

        # 4. Değerleme motoru ve HTTP uçları arsa detaylarını döndürmeli
        val = valuate_property(
            self.db,
            neighborhood="Akkent",
            listing_type="satilik",
            property_type="Arsa",
            sqm=500,
            days=0,
            land_zoning="imarli",
            land_deed="mustakil",
        )
        self.assertTrue(val["has_estimate"])
        self.assertEqual(val["comparables"][0]["ada_no"], "123")
        self.assertEqual(val["comparables"][0]["parsel_no"], "4")
        self.assertEqual(val["comparables"][0]["kaks_emsal"], "1.50")

        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(config.settings, "ingest_api_key", "land-test-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (100,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                port = srv.server_address[1]
                hdr = {"X-Api-Key": "land-test-key", "Content-Type": "application/json"}

                req_post = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/fsbo-ingest",
                    data=json.dumps(
                        {
                            "telegram_user_id": 100,
                            "items": [
                                {
                                    "url": "https://www.sahibinden.com/ilan/emlak-arsa-satilik-tarla-90000002/detay",
                                    "title": "Satılık Tarla İnköy",
                                    "price": 900_000,
                                    "gross_sqm": 3000,
                                    "location_text": "Kütahya / Merkez / İnköy Mah.",
                                    "seller_type": "Sahibinden",
                                    "advertiser_phone": "0533 444 33 22",
                                    "zoning_status": "Tarla",
                                    "kaks_emsal": "0.05",
                                    "gabari": "6.50",
                                    "deed_status": "Hisseli Tapu",
                                    "ada_no": "45",
                                    "parsel_no": "12",
                                }
                            ],
                        }
                    ).encode("utf-8"),
                    headers=hdr,
                    method="POST",
                )
                with urllib.request.urlopen(req_post, timeout=10) as rp:
                    dp = json.loads(rp.read().decode("utf-8"))
                self.assertEqual(dp["added"], 1)

                with urllib.request.urlopen(
                    urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/swipe-cards?uid=100&property_type=Tarla",
                        headers={"X-Api-Key": "land-test-key"},
                    ),
                    timeout=10,
                ) as rs:
                    ds = json.loads(rs.read().decode("utf-8"))
                self.assertEqual(len(ds["items"]), 1)
                item = ds["items"][0]
                self.assertEqual(item["zoning_status"], "Tarla")
                self.assertEqual(item["kaks_emsal"], "0.05")
                self.assertEqual(item["gabari"], "6.50")
                self.assertEqual(item["deed_status"], "Hisseli Tapu")
                self.assertEqual(item["ada_no"], "45")
                self.assertEqual(item["parsel_no"], "12")
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()

    def test_client_request_sqm_range_matching_and_api(self) -> None:
        import asyncio
        import json
        import urllib.request
        from unittest.mock import patch

        import config
        from services import ingest_server
        from services.normalizer import format_sqm_range, parse_sqm_range

        self.assertEqual(parse_sqm_range("farketmez"), (0, 0))
        self.assertEqual(parse_sqm_range("90-140"), (90, 140))
        self.assertEqual(parse_sqm_range("150-100"), (100, 150))
        self.assertEqual(parse_sqm_range("110+"), (110, 0))
        self.assertEqual(parse_sqm_range("maks 120"), (0, 120))
        self.assertEqual(format_sqm_range(90, 140, "net"), "90–140 m² Net")
        self.assertEqual(format_sqm_range(100, 0, "gross"), "100+ m² Brüt")
        self.assertEqual(format_sqm_range(0, 120, "net"), "≤ 120 m² Net")

        p_small = self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Küçük Daire 80 Net",
                "rooms": "2+1",
                "gross_sqm": 95,
                "net_sqm": 80,
                "price": 2_500_000,
                "created_by": 100,
            }
        )
        p_mid = self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Orta Daire 120 Brüt (est_net=105)",
                "rooms": "3+1",
                "gross_sqm": 120,
                "net_sqm": 0,
                "price": 3_200_000,
                "created_by": 100,
            }
        )
        p_big = self.db.add_property(
            {
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "title": "Büyük Daire 160 Net",
                "rooms": "4+1",
                "gross_sqm": 185,
                "net_sqm": 160,
                "price": 4_200_000,
                "created_by": 100,
            }
        )
        req_net = self.db.add_client_request(
            {
                "client_name": "Ayşe Hanım",
                "listing_type": "satilik",
                "property_type": "Daire",
                "city": "Kütahya",
                "district": "Merkez",
                "neighborhood": "Alipaşa",
                "min_sqm": 130,
                "max_sqm": 95,  # ters girildiğinde otomatik 95-130 olmalı
                "sqm_mode": "net",
                "max_price": 4_500_000,
            }
        )
        self.assertEqual((req_net["min_sqm"], req_net["max_sqm"]), (95, 130))
        matched_props = self.db.find_matching_properties(req_net)
        self.assertEqual([p["id"] for p in matched_props], [p_mid["id"]])

        # Ters yönlü (portföy -> eşleşen talepler) ve FSBO -> talep eşleştirmesi
        self.assertEqual([r["id"] for r in self.db.find_matching_requests(p_mid)], [req_net["id"]])
        self.assertEqual(self.db.find_matching_requests(p_small), [])
        self.assertEqual(self.db.find_matching_requests(p_big), [])

        fsbo_fit, _ = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-91000001/detay",
                "title": "Satılık 3+1 Daire",
                "price": 3_400_000,
                "gross_sqm": 130,
                "net_sqm": 115,
                "location_text": "Kütahya / Merkez / Alipaşa Mah.",
                "seller_type": "Sahibinden",
                "advertiser_phone": "0532 100 20 30",
            }
        )
        fsbo_too_small, _ = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-91000002/detay",
                "title": "Satılık 2+1 Küçük Daire",
                "price": 2_400_000,
                "gross_sqm": 90,
                "net_sqm": 75,
                "location_text": "Kütahya / Merkez / Alipaşa Mah.",
                "seller_type": "Sahibinden",
                "advertiser_phone": "0532 100 20 31",
            }
        )
        self.assertEqual([m["id"] for m in self.db.match_fsbo_with_requests(fsbo_fit)], [req_net["id"]])
        self.assertEqual(self.db.match_fsbo_with_requests(fsbo_too_small), [])

        # HTTP POST /api/requests & GET /api/requests/{id}/matches
        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(config.settings, "ingest_api_key", "req-sqm-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (100,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                port = srv.server_address[1]
                hdr = {"X-Api-Key": "req-sqm-key", "Content-Type": "application/json"}
                req_post = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/requests",
                    data=json.dumps(
                        {
                            "telegram_user_id": 100,
                            "client_name": "Mehmet Bey",
                            "listing_type": "satilik",
                            "property_type": "Daire",
                            "neighborhood": "Alipaşa",
                            "min_sqm": 140,
                            "max_sqm": 200,
                            "sqm_mode": "gross",
                            "max_price": 5_000_000,
                        }
                    ).encode("utf-8"),
                    headers=hdr,
                    method="POST",
                )
                with urllib.request.urlopen(req_post, timeout=10) as rp:
                    dp = json.loads(rp.read().decode("utf-8"))
                self.assertTrue(dp["ok"])
                new_req_id = dp["item"]["id"]
                self.assertEqual(dp["item"]["sqm_mode"], "gross")
                self.assertEqual((dp["item"]["min_sqm"], dp["item"]["max_sqm"]), (140, 200))

                with urllib.request.urlopen(
                    urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/requests/{new_req_id}/matches?uid=100",
                        headers={"X-Api-Key": "req-sqm-key"},
                    ),
                    timeout=10,
                ) as rm:
                    dm = json.loads(rm.read().decode("utf-8"))
                self.assertEqual([p["id"] for p in dm["properties"]], [p_big["id"]])
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()

    def test_agency_scorecard_duration_drops_and_api(self) -> None:
        import asyncio
        import json
        import urllib.request
        from datetime import date
        from unittest.mock import patch

        import config
        from services import ingest_server
        from services.market.agency_scorecard import compute_agency_scorecard, parse_listing_start_date

        ref_today = date(2027, 1, 1)
        self.assertEqual(parse_listing_start_date("20 Aralık 2026", today=ref_today), date(2026, 12, 20))
        self.assertEqual(parse_listing_start_date("15.11.2026", today=ref_today), date(2026, 11, 15))
        self.assertEqual(parse_listing_start_date("Dün", today=ref_today), date(2026, 12, 31))

        # Ofis A: 2 ilan (1'i 20 günde %10 indirimli, 1'i 40 gündür sabit)
        a1, _ = self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-92000001/detay",
                "title": "Ofis A İlan 1",
                "price": 3_000_000,
                "gross_sqm": 120,
                "net_sqm": 100,
                "location_text": "Kütahya / Merkez / Alipaşa Mah.",
                "seller_type": "Emlak Ofisinden",
                "advertiser_name": "Kütahya Prestij Emlak — Ali Kaya",
                "listing_date": "12 Aralık 2026",
            }
        )
        # Fiyat indirimi kaydı oluştur
        self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-92000001/detay",
                "price": 2_700_000,
            }
        )
        self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-92000002/detay",
                "title": "Ofis A İlan 2",
                "price": 3_500_000,
                "gross_sqm": 120,
                "net_sqm": 100,
                "location_text": "Kütahya / Merkez / Fatih Mah.",
                "seller_type": "Emlak Ofisinden",
                "advertiser_name": "Kütahya Prestij Emlak — Veli Can",
                "listing_date": "22 Kasım 2026",
            }
        )

        # Ofis B: 3 ilan (hepsi 70+ gündür sabit -> Uzun Süre Bekleten)
        for i in range(3):
            self.db.upsert_fsbo_ingest(
                {
                    "url": f"https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-9200001{i}/detay",
                    "title": f"Ofis B İlan {i}",
                    "price": 4_000_000,
                    "gross_sqm": 115,
                    "net_sqm": 100,
                    "location_text": "Kütahya / Merkez / Dumlupınar Mah.",
                    "seller_type": "Emlak Ofisinden",
                    "advertiser_name": "Sabit Fiyat Gayrimenkul",
                    "listing_date": "15 Ekim 2026",
                }
            )

        # Bireysel FSBO ilanı (karnede yer almamalı!)
        self.db.upsert_fsbo_ingest(
            {
                "url": "https://www.sahibinden.com/ilan/emlak-konut-satilik-daire-92000099/detay",
                "title": "Sahibinden Daire",
                "price": 2_800_000,
                "gross_sqm": 110,
                "net_sqm": 95,
                "location_text": "Kütahya / Merkez / Alipaşa Mah.",
                "seller_type": "Sahibinden",
                "advertiser_name": "Ahmet Bireysel",
            }
        )

        sc = compute_agency_scorecard(self.db, sort_by="drops", today=ref_today)
        self.assertEqual(sc["summary"]["total_firms"], 2)
        self.assertEqual(sc["summary"]["total_listings"], 5)
        self.assertEqual(sc["summary"]["firms_with_drops"], 1)
        f_top = sc["firms"][0]
        self.assertEqual(f_top["agency_name"], "Kütahya Prestij Emlak")
        self.assertEqual(f_top["total_listings"], 2)
        self.assertEqual(f_top["drop_count"], 1)
        self.assertEqual(f_top["drop_rate_pct"], 50)
        self.assertEqual(f_top["avg_drop_pct"], -10.0)
        self.assertEqual(f_top["avg_days"], 30.0)  # (20 + 40) / 2
        self.assertIn("İndirim", f_top["behavior_tag"])

        f_b = sc["firms"][1]
        self.assertEqual(f_b["agency_name"], "Sabit Fiyat Gayrimenkul")
        self.assertEqual(f_b["drop_count"], 0)
        self.assertGreaterEqual(f_b["avg_days"], 70.0)
        self.assertIn("Uzun", f_b["behavior_tag"])

        # HTTP GET /api/agency-scorecard kontrolü
        loop = asyncio.new_event_loop()
        srv = None
        try:
            with (
                patch.object(ingest_server, "db", self.db),
                patch.object(config.settings, "ingest_api_key", "ag-sc-key"),
                patch.object(config.settings, "ingest_port", 0),
                patch.object(config.settings, "admin_ids", (100,)),
            ):
                srv = ingest_server.start_ingest_server(None, loop)
                port = srv.server_address[1]
                with urllib.request.urlopen(
                    urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/agency-scorecard?uid=100&sort=drops&q=Prestij",
                        headers={"X-Api-Key": "ag-sc-key"},
                    ),
                    timeout=10,
                ) as ra:
                    da = json.loads(ra.read().decode("utf-8"))
                self.assertTrue(da["ok"])
                self.assertEqual(len(da["firms"]), 1)
                self.assertEqual(da["firms"][0]["agency_name"], "Kütahya Prestij Emlak")
        finally:
            if srv:
                srv.shutdown()
                srv.server_close()
            loop.close()


if __name__ == "__main__":
    unittest.main()
