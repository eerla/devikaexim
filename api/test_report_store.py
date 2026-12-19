import json
import unittest
from unittest.mock import MagicMock
from fastapi import HTTPException
from google.api_core.exceptions import Conflict
from api import main


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.report = dict(report_date="17.12.2026", market="Guntur", state="Andhra Pradesh",
                           prices=[dict(category="AC", variety="TEJA", min=17000, max=19500)])
        self.client = MagicMock()
        self.entries = main.price_rows(self.report)
        self.past = main.history_rows(self.report)
        self.state(self.entries, self.past)

    def state(self, entries, past):
        snapshot = json.dumps(dict(entries=entries, past=past))
        self.client.query.return_value.result.return_value = [{"snapshot": snapshot}]

    def test_duplicate_extra_draft(self):
        self.report["report_date"] = "2026-12-17"
        result = main.write_report(self.client, self.report)
        self.assertEqual(result["action"], "duplicate")
        self.assertEqual(result["historical_count"], 0)
        self.assertEqual(self.client.query.call_count, 1)

    def test_replace_and_stale_approval(self):
        self.report["prices"][0]["variety"] = "BULLET"
        info = main.write_report(self.client, self.report, preview=True)
        self.assertEqual(info["action"], "replace")
        for version in (None, "wrong"):
            with self.assertRaises(HTTPException) as error:
                main.write_report(self.client, self.report, expected=version)
            self.assertEqual(error.exception.status_code, 409)
        saved = main.write_report(self.client, self.report, expected=info["version"])
        self.assertEqual(saved["action"], "replace")
        config = self.client.query.call_args.kwargs["job_config"]
        keys = next(json.loads(p.value) for p in config.query_parameters if p.name == "keys")
        self.assertCountEqual(keys, [["Teja", "Best"], ["BULLET", "Best"]])

    def test_same_empty_snapshot_one_job(self):
        self.state([], [])
        main.write_report(self.client, self.report)
        slot = self.client.query.call_args.kwargs["job_id"]
        self.report["prices"][0]["max"] += 500
        self.client.query.side_effect = [self.client.query.return_value, Conflict("concurrent")]
        self.client.get_job.return_value.error_result = None
        with self.assertRaises(HTTPException) as error:
            main.write_report(self.client, self.report)
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.client.query.call_args.kwargs["job_id"], slot)

    def test_reject_duplicate_rows_and_empty_replacement(self):
        self.report["prices"] *= 2
        for rows in (self.report["prices"], []):
            with self.assertRaises(HTTPException):
                main.write_report(self.client, dict(self.report, prices=rows))
        self.client.query.assert_not_called()

    def test_preserve_unrelated_keys(self):
        self.assertEqual(main.previous_history_keys(self.entries, self.past), {("Teja", "Best")})
        self.past[0]["max_price"] += 1
        self.assertEqual(main.previous_history_keys(self.entries, self.past), set())

    def test_text_aliases_stay_distinct(self):
        prices = [dict(variety=name, category="AC", min=17000, max=19000)
                  for name in ("SHARK", "SYNGENTA DESAVALI", "334")]
        rows = main.history_rows(dict(self.report, prices=prices))
        self.assertEqual([r["variety"] for r in rows], ["SHARK", "SYNGENTA DESAVALI", "334/Sannam"])
