"""Regression contract for the two columns and new arrivals on 17 December."""
import unittest
import json
from copy import deepcopy
from unittest.mock import MagicMock, patch

from api import main, report_image, telegram_reports


EXPECTED = [
    ("AC", "TEJA", 17000, 19500),
    ("AC", "TEJA GENERAL MARKET", 18500, 19500),
    ("AC", "TEJA DELUXE", 20000, 20000),
    ("AC", "341", 20000, 23500),
    ("AC", "ARMOUR", 18000, 20500),
    ("AC", "GANESH ARMOUR/TOP GUN", 21000, 21000),
    ("AC", "334/S10", 21000, 28000),
    ("AC", "SHARK", 17500, 19000),
    ("AC", "SYNGENTA BALLARI", 20000, 21500),
    ("AC", "SYNGENTA DESAVALI", 20000, 22000),
    ("AC", "ROMI 26", 17500, 19500),
    ("AC", "NO 5", 20000, 25000),
    ("AC", "2043", 30000, 35000),
    ("AC", "BULLET", 19000, 23000),
    ("AC", "BANGARAM", 22000, 25000),
    ("AC", "355 BYADGI", 20000, 22500),
    ("AC", "355 BYADGI DELUXE", 23000, 23000),
    ("AC", "TEJA TALU", 14500, 15500),
    ("AC", "SEED TALU", 14000, 16000),
    ("NEW", "SEED", 20000, 22500),
    ("NEW", "TEJA", 17500, 19000),
    ("NEW", "SEED TALU", 16000, 18000),
]


class SheetTest(unittest.TestCase):
    def setUp(self):
        self.sheet = dict(date="17.12.2026", arrivals={"ac": 50000, "new": 12000},
                          section_counts=[8, 11, 3], status="AC Market steady",
                          summary=["Mostly sale", "Dry Qlts rare, mostly pala Qlts"],
                          rows=[[*row, "Some lots" if row[1].endswith("BYADGI DELUXE") else ""]
                                for row in EXPECTED])

    def test_mismatch(self):
        for change in ("missing", "wrong", "merged", "count", "duplicate"):
            with self.subTest(change=change), self.assertRaises(ValueError):
                other = deepcopy(self.sheet)
                if change == "missing":
                    other["rows"].pop()
                    other["section_counts"][-1] -= 1
                elif change == "wrong":
                    other["rows"][15][3] += 500
                elif change == "count":
                    other["section_counts"][0] -= 1
                elif change == "duplicate":
                    other["rows"][1] = other["rows"][0]
                else:
                    other["rows"][1][1] = "TEJA SPECIAL"
                report_image.reconcile(self.sheet, other)

    def test_round_trip(self):
        second = deepcopy(self.sheet)
        second["rows"].reverse()
        self.check_pipeline(report_image.reconcile(self.sheet, second))

    def test_one_extra_read_only(self):
        broken = deepcopy(self.sheet)
        broken["rows"].pop()
        with patch.object(report_image, "transcribe", side_effect=[broken, self.sheet, self.sheet]) as read:
            self.assertEqual(report_image.verified_readings(None, "")["matched_prices"], 22)
            self.assertEqual(read.call_count, 3)
        with patch.object(report_image, "transcribe", return_value=broken) as read:
            with self.assertRaises(report_image.IncompleteReport):
                report_image.verified_readings(None, "")
            self.assertEqual(read.call_count, 3)
        with patch.object(report_image, "transcribe", return_value=self.sheet) as read:
            report_image.verified_readings(None, "")
            self.assertEqual(read.call_count, 2)

    def check_pipeline(self, raw):
        report, body = telegram_reports.preview(raw)
        self.assertIn("22 price rows", body)
        self.assertIn("Some lots", body)
        self.assertEqual(report["market_status"], "steady")
        self.assertEqual(report["report_date"], "17.12.2026")
        self.assertEqual(report["arrivals"], {"ac": "50,000 bags approx", "new": "12,000 bags approx"})
        self.assertTrue(any("pala" in s.lower() for s in report["summary"]))
        self.assertLessEqual(len(body.encode("utf-16-le")), 8192)
        client = MagicMock()
        client.query.return_value.result.return_value = [{"snapshot": '{"entries":[],"past":[]}'}]
        with patch.object(main, "get_bq_client", return_value=client):
            saved = main.publish_report(report)
        self.assertEqual(saved["historical_rows_written"], 22)
        params = {p.name: p.value for p in client.query.call_args.kwargs["job_config"].query_parameters
                  if p.name in ("prices", "history")}
        latest, history = json.loads(params["prices"]), json.loads(params["history"])
        self.assertEqual(len({(p["variety"], p["grade"]) for p in history}), 22)
        self.assertCountEqual([(p["min_price"], p["max_price"]) for p in history],
                              [(row[2], row[3]) for row in EXPECTED])
        # Mirror chilli_prices_clean's partition key, including a prior stale label.
        clean = {(r["category"], r["variety"]): r for r in latest}
        clean["AC", "OLD"] = dict(latest[0], variety="OLD", ingested_at="2026-01-01", summary_text="")
        client.query.return_value.result.return_value = list(clean.values())
        result = main.fetch_latest_prices(client)
        self.assertEqual(report["summary"], result["summary"])
        self.assertEqual(report["arrivals"], result["arrivals"])
        self.assertCountEqual([(p["category"], p["variety"], p["min"], p["max"])
                               for p in result["prices"]], EXPECTED)
        for p in result["prices"]:
            self.assertEqual(p["mid"], (p["min"] + p["max"]) // 2)
        return result
