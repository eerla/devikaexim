"""Exercise the enquiry route without writing orders or sending Telegram messages."""
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient

from api import main


class TelegramTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict(os.environ, TELEGRAM_BOT_TOKEN="test", TELEGRAM_CHAT_ID="123"))
        self.enterContext(patch.object(main, "ensure_enquiries_table"))
        db = self.enterContext(patch.object(main, "get_bq_client"))
        self.insert = db.return_value.insert_rows_json
        self.insert.return_value = []
        self.post = AsyncMock(return_value=httpx.Response(200, json={"ok": True}))
        self.enterContext(patch.object(httpx.AsyncClient, "post", self.post))

    def submit(self, **fields):
        response = self.client.post("/api/enquiries", json={
            "name": "Test & <Company>", "phone": "0000000000", **fields
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "success")
        return response.json()["enquiry_id"]

    def test_secret_manager_line_endings(self):
        with patch.dict(os.environ, TELEGRAM_BOT_TOKEN=" test\r\n", TELEGRAM_CHAT_ID="-123\n"):
            self.submit()
        self.post.assert_awaited_once()
        self.assertEqual(self.post.await_args.args[0], "https://api.telegram.org/bottest/sendMessage")
        self.assertEqual(self.post.await_args.kwargs["json"]["chat_id"], "-123")

    def test_optional_fields(self):
        for fields in ({}, {"message": None}, {"message": ""}, {"message": "   "}):
            self.post.reset_mock()
            enquiry_id = self.submit(**fields)
            self.post.assert_awaited_once()
            payload = self.post.await_args.kwargs["json"]
            self.assertEqual(payload["chat_id"], "123")
            self.assertIn(enquiry_id, payload["text"])
            self.assertIn("No message", payload["text"])
            self.assertNotIn("None", payload["text"])

    def test_html_and_quantity(self):
        self.submit(message="Price < 500 & delivery", quantity_quintals=2)
        text = self.post.await_args.kwargs["json"]["text"]
        self.assertIn("Test &amp; &lt;Company&gt;", text)
        self.assertIn("Price &lt; 500 &amp; delivery", text)
        self.assertIn("2 quintals", text)

    def test_rejection_and_timeout_do_not_duplicate_orders(self):
        self.post.side_effect = [httpx.Response(403), httpx.ReadTimeout("offline")]
        self.submit()
        self.submit()
        self.assertEqual(self.insert.call_count, 2)
        self.assertEqual(self.post.await_count, 2)

    def test_missing_config(self):
        with patch.dict(os.environ, TELEGRAM_BOT_TOKEN=""):
            self.submit()
        self.post.assert_not_called()
