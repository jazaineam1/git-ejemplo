"""Offline tests. No network, keys or invented offers."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import collect_offers as collector
from scripts.collect_offers import extract_specs, as_offer, collect, matches_target, safe_url

class CollectorTests(unittest.TestCase):
    def test_specs(self):
        s=extract_specs("Lenovo Legion RTX 4060 8GB GDDR6 RAM 32GB SSD 1TB OLED")
        self.assertEqual((s["ram"],s["ssd"],s["vram"],s["gpu"],s["screen"]),(32,1024,8,"nvidia","OLED"))
    def test_unknown_specs(self):
        self.assertIsNone(extract_specs("Laptop RTX 4060")["ram"])
    def test_refuse_ambiguous_usd_amount(self):
        self.assertIsNone(as_offer({"title":"Laptop","link":"https://example.com/a","extracted_price":799},"2026-10-25"))
    def test_reject_unsafe_url(self):
        self.assertFalse(safe_url("javascript:alert(1)"))
    def test_dedupe(self):
        item={"title":"RTX 4060","link":"https://shop.example/x","extracted_price":4700000}
        self.assertEqual(len(collect([{"shopping_results":[item,item]}],"2026-10-25")),1)
    def test_reject_description_memory_conflict(self):
        row = {"title": "GPU RTX 5060 Ti 16GB GDDR7", "link": "https://shop.test/conflict",
               "extracted_price": 2_100_000}
        for snippet in ("Memoria de video dedicada: 8 GB. RAM del sistema 16 GB.",
                        "Memoria gráfica dedicada 8GB GDDR7. RAM 16GB."):
            with self.subTest(snippet=snippet):
                self.assertIsNone(as_offer({**row, "snippet": snippet}, "2026-12-20"))
        self.assertIsNotNone(as_offer({**row, "snippet": "Memoria gráfica dedicada 16 GB. RAM 8 GB."}, "2026-12-20"))

    def test_partial_provider_failure_keeps_previous(self):
        row = {"title": "GPU RTX 5060 Ti 16GB GDDR7", "link": "https://shop.test/card", "extracted_price": 2_100_000}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "offers.json"
            out.write_text("existing")
            with patch.dict(os.environ, {"SERPAPI_KEY":"fixture","PC_RADAR_QUERIES":"","PC_RADAR_MAX_QUERIES":"2"}), patch.object(collector, "OUTPUT", out), patch.object(collector,"fetch_shopping",side_effect=[{"shopping_results":[row]}, RuntimeError("fixture error")]):
                self.assertEqual(collector.main(), 1)
                self.assertEqual(out.read_text(), "existing")
            with patch.dict(os.environ, {"SERPAPI_KEY":""}), patch.object(collector,"OUTPUT",out):
                self.assertEqual(collector.main(), 2)
                self.assertEqual(out.read_text(), "existing")

    def test_no_invented_coupon(self):
        obj=as_offer({"title":"RTX 4060","link":"https://shop.example/pc","extracted_price":4700000,"extracted_old_price":5000000},"2026-10-25")
        self.assertEqual(obj["coupon"],0)
        self.assertIsNone(obj["shipping"])
        self.assertFalse(obj["verified"])

    def test_target_parser_matrix(self):
        fixtures = [
            ("Lenovo Legion RTX 4060 8GB GDDR6 RAM 32GB SSD 1TB OLED", (32,1024,8), None),
            ("Torre RTX 5060 Ti 32GB RAM 1TB SSD", (32,1024,None), None),
            ("Torre RTX 5060 Ti 16GB 32GB DDR5 SSD 1TB", (32,1024,16), "tower"),
            ("Torre RTX 5060 Ti 8GB 32GB RAM SSD 1TB", (32,1024,8), None),
            ("GPU RTX 5060 Ti 16GB GDDR7", (None,None,16), "card"),
            ("Torre RTX 5060 Ti 16GB SSD 1TB", (None,1024,16), None),
            ("RAM 32GB SSD", (32,None,None), None),
            ("GPU RTX 5060 Ti 16GB / 8GB variants", (None,None,None), None),
            ("GPU RTX 5060 Ti 8GB / 16GB GDDR7", (None,None,None), None),
            ("GPU RTX 5060 Ti 16/8GB", (None,None,None), None),
            ("GPU RTX 5060 Ti 16GB / RTX 5060 8GB", (None,None,None), None),
            ("Portátil RTX 5060 Ti 16GB GDDR7 32GB RAM SSD 1TB", (32,1024,16), None),
            ("PC gamer RTX-5060Ti 16G 32 GB RAM NVMe 1,0TB", (32,1024,16), "tower"),
            ("GPU RTX 5060 Ti 16GB opciones a elegir", (None,None,16), None),
            ("Torre RTX 5060 Ti 16GB GDDR7 32GB RAM SSD 1TB / 2TB SSD", (32,None,16), None),
            ("Soporte para GPU RTX 5060 Ti 16GB GDDR7", (None,None,16), None),
            ("GPU RTX 5060 16GB GDDR7", (None,None,16), None),
            ("Torre RTX 5060 Ti 16GB 32GB RAM 512GB SSD", (32,512,16), None),
            ("Torre RTX 5060 Ti 16 GB RAM SSD 1TB", (16,1024,None), None),
        ]
        for title, expected_specs, kind in fixtures:
            with self.subTest(title=title):
                specs = extract_specs(title)
                self.assertEqual(tuple(specs[k] for k in ("ram","ssd","vram")), expected_specs)
                actual = [target for target in ("tower","card") if matches_target({"title": title, **specs}, target)]
                self.assertEqual(actual, [kind] if kind else [])

    def test_cli_default_separates_candidates_and_keeps_them_unverified(self):
        titles = [
            "GPU RTX 5060 Ti 8GB GDDR7",
            "Torre RTX 5060 Ti 32GB RAM SSD 1TB",
            "GPU RTX 5060 Ti 16GB GDDR7",
            "Torre RTX 5060 Ti 16GB 32GB DDR5 SSD 1TB",
        ]
        rows = [{"title": title, "link": f"https://shop.test/{i}", "extracted_price": 4_250_000}
                for i, title in enumerate(titles)]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "offers.json"
            with patch.dict(os.environ, {"SERPAPI_KEY": "fixture", "PC_RADAR_QUERIES": "", "PC_RADAR_MAX_QUERIES": "4"}), \
                 patch.object(collector, "OUTPUT", out), \
                 patch.object(collector, "fetch_shopping", return_value={"shopping_results": rows}) as fetch:
                self.assertEqual(collector.main(), 0)
                self.assertEqual(fetch.call_count, 4)
                data = json.loads(out.read_text())
                self.assertEqual([(o["radar_target"],o["title"]) for o in data["offers"]],
                                 [("tower", titles[3]), ("card", titles[2])])
                self.assertTrue(all(not o["verified"] and o["shipping"] is None for o in data["offers"]))
                existing = out.read_bytes()
                fetch.return_value = {"shopping_results": rows[:2]}
                self.assertEqual(collector.main(), 1)
                self.assertEqual(out.read_bytes(), existing)

    def test_manual_queries_are_not_restricted_to_radar_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "offers.json"
            row = {"title": "Portátil RTX 4060 8GB GDDR6", "link": "https://shop.test/model", "extracted_price": 4_250_000}
            with patch.dict(os.environ, {"SERPAPI_KEY": "fixture", "PC_RADAR_QUERIES": "portátil RTX 4060"}), \
                 patch.object(collector, "OUTPUT", out), \
                 patch.object(collector, "fetch_shopping", return_value={"shopping_results": [row]}):
                self.assertEqual(collector.main(), 0)
                self.assertNotIn("radar_target", json.loads(out.read_text())["offers"][0])

if __name__=="__main__":unittest.main()
