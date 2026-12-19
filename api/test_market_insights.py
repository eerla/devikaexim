"""Offline Phase 3 checks. No live writes or outbound messages."""
import json
import os
import unittest
from unittest.mock import MagicMock, patch

from api import main, market_insights as mi, report_store, telegram_reports


def price(value, label="TEJA", category="AC", **extra):
    return dict(category=category, variety=label, min=value, max=value, **extra)


class InsightTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, PRICE_ALERT_PERCENT="10"))
        self.report = dict(report_date="17.12.2024", market="Guntur", state="Andhra Pradesh",
                           prices=[price(22000)], commentary="The market was steady.",
                           summary=["Medium lots available."], arrivals={"ac": "500 bags"})

    def test_threshold_in_both_directions(self):
        for value, alert in [(22000, True), (18000, True), (21999, False), (20000, False)]:
            result = mi.compare([price(value)], [price(20000)], "2024-12-15")
            self.assertEqual(result["alerts"], int(alert))
            self.assertEqual(result["rows"][0]["change"], value-20000)
        with patch.dict(os.environ, PRICE_ALERT_PERCENT="15"):
            self.assertEqual(mi.compare([price(22000)], [price(20000)], "2024-12-15")["alerts"], 0)

    def test_ignore_missing_ambiguous_and_other_grades(self):
        for prior in ([], [price(0)], [price(10000, category="NEW")],
                      [price(10000, label="TEJA DELUXE")], [price(10000, note="General market")],
                      [price(10000), price(11000)]):
            self.assertEqual(mi.compare([price(20000)], prior, None)["rows"], [None])
        self.assertEqual(mi.compare([price(20000, label="TEJA GENERAL MARKET")],
                                    [price(18000, note="General market")], "2024-12-15")["matched"], 1)

    def test_price_units(self):
        rows = [price(21000), price(180.25, unit="kg")]
        mi.normalize_text_prices(rows, "TEJA 21,000 and quoted at 180.25/kg")
        self.assertEqual([p["mid"] for p in rows], [21000, 18025])
        mi.normalize_text_prices([dict(min=17000, max=19500)], "TEJA 17000,19500")
        with self.assertRaises(ValueError):
            mi.normalize_text_prices([price(2100000)], "TEJA 21000")
        with self.assertRaises(ValueError):
            mi.normalize_text_prices([price(21000, unit="kg")], "TEJA 21000")

    def test_same_call_and_no_commentary_in_duplicate_identity(self):
        client = MagicMock()
        client.responses.create.return_value.output = [MagicMock(content=[MagicMock(text=json.dumps(self.report))])]
        with patch.object(main, "OpenAI", return_value=client), patch.object(main, "OPENAI_API_KEY", "test"), \
                patch.object(main, "with_comparisons", side_effect=lambda r: r):
            raw = main.extract_text_report("TEJA 22000 market steady")
        client.responses.create.assert_called_once()
        self.assertEqual(raw["commentary"], self.report["commentary"])
        report, body = telegram_reports.preview(raw)
        self.assertIn("AI commentary", body)
        rows = main.price_rows(report)
        alternate = main.price_rows(dict(report, commentary="Another description."))
        self.assertEqual(report_store.signature(rows), report_store.signature(alternate))
        self.assertEqual(report_store.price_count(rows), 1)
        db = MagicMock()
        db.query.return_value.result.return_value = rows
        result = main.fetch_latest_prices(db)
        self.assertEqual(result["commentary"], raw["commentary"])
        self.assertEqual(result["summary"], raw["summary"])
        self.assertEqual(len(result["prices"]), 1)

    def test_invalid_commentary_is_omitted(self):
        for note in ("Buy tomorrow", "Price rose 20%", "https://invalid", "a" * 250, None):
            self.assertEqual(mi.commentary(note), "")

    def test_comparison_query_and_telegram(self):
        db = MagicMock()
        db.query.return_value.result.return_value = [
            dict(category="AC", variety="TEJA", min_price=17000, max_price=19500,
                 note="", trading_day="2024-12-15")]
        result = main.with_comparisons(self.report, db)
        self.assertIn("trading_day < @day", db.query.call_args.args[0])
        self.assertEqual(result["comparison"]["previous_date"], "2024-12-15")
        _, body = telegram_reports.preview(result)
        self.assertIn("⚠ AC", body)
        self.assertIn("+20.55%", body)
        self.assertIn("2024-12-15", body)

    def test_read_failure_keeps_raw_prices(self):
        db = MagicMock()
        db.query.side_effect = RuntimeError()
        report = main.with_comparisons(dict(self.report, comparison={"fake": True}), db)
        self.assertNotIn("comparison", report)
        self.assertEqual(report["prices"], self.report["prices"])

    def test_long_report_keeps_one_approval(self):
        bot = MagicMock()
        telegram_reports.send_preview(bot, "a" * 3000 + "\n" + "b" * 3000, reply_markup={"buttons": []})
        self.assertEqual(bot.send.call_count, 2)
        self.assertNotIn("reply_markup", bot.send.call_args_list[0].kwargs)
        self.assertIn("reply_markup", bot.send.call_args_list[1].kwargs)
