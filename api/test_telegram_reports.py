"""Exercise the webhook through FastAPI without external services."""
import os
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from api import main
from api import telegram_reports as tg


class FakeRecords:
    def __init__(self):
        self.files = {}

    def document(self, key):
        files = self.files

        class Document:
            def create(self, value):
                if key in files:
                    raise tg.AlreadyExists("exists")
                files[key] = value

            def get(self):
                return Mock(to_dict=lambda: files.get(key))

            def delete(self):
                files.pop(key)

        return Document()

    def where(self, *, filter):
        query = Mock()
        query.limit.return_value.stream.return_value = [
            Mock(reference=self.document(k)) for k, v in self.files.items()
            if v["cleanup_at"] <= filter.value]
        return query


class TelegramReportsTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, TELEGRAM_BOT_TOKEN="test",
            TELEGRAM_ADMIN_IDS="12, 34", TELEGRAM_WEBHOOK_SECRET="test-secret",
            TELEGRAM_FIRESTORE_DATABASE="test-only"))
        self.client = self.enterContext(TestClient(main.app))
        self.records = FakeRecords()
        self.enterContext(patch.object(tg.firestore, "Client")).return_value.collection.return_value = self.records
        self.call = self.enterContext(patch.object(tg.Bot, "call"))
        self.cards = self.enterContext(patch.object(tg.market_cards, "deliver"))
        self.text = self.enterContext(patch.object(main, "extract_text_report"))
        self.image = self.enterContext(patch.object(main, "extract_image_report"))
        self.publish = self.enterContext(patch.object(main, "publish_report"))
        self.plan = self.enterContext(patch.object(main, "inspect_report", return_value={
            "action": "publish", "version": "v1",
        }))
        self.report = {"report_date": "17.12.2024", "prices": [
            {"category": "AC", "variety": "TEJA", "min": 12000, "max": 14000}]}
        self.image.return_value = self.text.return_value = self.report
        self.publish.return_value = {"prices_count": 1, "report_date": self.report["report_date"]}

    def send(self, user=12, kind="private", secret="test-secret", button=None, **fields):
        message = {"chat": {"id": user, "type": kind}, "message_id": 456, **fields}
        sender = {"id": user}
        if button:
            update = {"update_id": 2, "callback_query": {"from": sender, "message": message,
                                                       "data": button, "id": "callback"}}
        else:
            update = {"update_id": 1, "message": {"from": sender, **message}}
        return self.client.post("/api/telegram/webhook", json=update,
            headers={"X-Telegram-Bot-Api-Secret-Token": secret}).status_code

    def draft(self):
        self.assertEqual(self.send(text="Guntur report"), 200)
        options = self.call.call_args.kwargs
        self.assertIn("12,000", options["text"])
        self.assertIn("17.12.2024", options["text"])
        self.cards.assert_not_called()
        self.publish.assert_not_called()
        return options["reply_markup"]["inline_keyboard"][0][0]["callback_data"]

    def test_private_resend_only_reads_published_prices(self):
        with patch.object(main, "get_latest_prices", return_value={**self.report, "report_date":"2024-12-17"}) as latest:
            self.send(text="/cards", kind="group")
            self.send(text="/cards", user=99)
            latest.assert_not_called()
            self.send(text="/cards")
            self.send(text="/cards")
            latest.assert_called_once()
            self.cards.assert_called_once_with("test", 12, self.report)
            self.publish.assert_not_called()
            self.text.assert_not_called()

    def test_access(self):
        self.assertEqual(self.send(secret="bad", text="x"), 403)
        self.send(user=99, text="x")
        self.send(kind="group", text="x")
        with patch.dict(os.environ, TELEGRAM_ADMIN_IDS=""):
            self.assertEqual(self.send(text="x"), 404)
        self.text.assert_not_called()
        self.call.assert_not_called()
        self.assertFalse(self.records.files)

    def test_approval_and_replays(self):
        button = self.draft()
        self.send(text="Guntur report")
        self.text.assert_called_once()
        self.send(user=34, button=button)
        self.send(kind="group", button=button)
        self.cards.assert_not_called()
        self.publish.assert_not_called()
        self.send(button=button)
        self.send(button=button)
        self.publish.assert_called_once_with(tg.Report.model_validate(self.report).model_dump(), expected="v1")
        self.cards.assert_called_once_with("test", 12, tg.Report.model_validate(self.report).model_dump())

    def test_card_failure_keeps_publication_final(self):
        self.cards.side_effect = RuntimeError("unreachable")
        button = self.draft()
        self.assertEqual(self.send(button=button), 200)
        self.assertIn("Prices are saved", self.call.call_args.kwargs["text"])
        self.send(button=button)
        self.publish.assert_called_once()
        self.cards.assert_called_once()

    def test_duplicate_at_commit_skips_cards(self):
        self.publish.return_value = {"action": "duplicate"}
        self.send(button=self.draft())
        self.cards.assert_not_called()

    def test_duplicate_has_no_publish_button(self):
        self.plan.return_value = {"action": "duplicate"}
        self.send(text="same report")
        self.assertNotIn("reply_markup", self.call.call_args.kwargs)
        self.cards.assert_not_called()
        self.publish.assert_not_called()

    def test_replacement_must_be_explicit(self):
        self.plan.return_value = dict(action="replace", version="v2", previous_count=5, new_count=1)
        button = self.draft()
        self.assertTrue(button.startswith("replace:"))
        self.send(button=button.replace("replace:", "publish:"))
        self.cards.assert_not_called()
        self.publish.assert_not_called()
        self.send(button=button)
        self.send(button=button)
        self.publish.assert_called_once()
        self.assertEqual(self.publish.call_args.kwargs["expected"], "v2")
        self.cards.assert_called_once()

    def test_skip_messages_before_activation(self):
        with patch.dict(os.environ, TELEGRAM_ACTIVE_FROM="200"):
            self.send(date=199, text="old report")
            self.text.assert_not_called()
            self.send(date=201, text="new report")
            self.text.assert_called_once_with("new report")

    def test_discard(self):
        button = self.draft()
        self.send(button=button.replace("publish:", "discard:"))
        self.send(button=button)
        self.cards.assert_not_called()
        self.publish.assert_not_called()

    def test_expiry(self):
        button = self.draft()
        key = next(k for k in self.records.files if k.endswith(button.split(":")[1]))
        self.records.files[key]["expires"] = 0
        self.send(button=button)
        self.cards.assert_not_called()
        self.publish.assert_not_called()

    def test_partial_write_does_not_retry(self):
        button = self.draft()
        self.publish.side_effect = RuntimeError()
        self.send(button=button)
        self.assertIn("Check BigQuery", self.call.call_args.kwargs["text"])
        self.send(button=button)
        self.publish.assert_called_once()

    def test_photo(self):
        with patch.object(tg.Bot, "image", return_value=("encoded", "report.jpg")) as download:
            self.send(photo=[{"file_id": "small"}, {"file_id": "large"}])
        download.assert_called_once_with({"file_id": "large"})
        self.image.assert_called_once_with("encoded", "report.jpg")
        self.assertIn("reply_markup", self.call.call_args.kwargs)
        self.cards.assert_not_called()
        self.publish.assert_not_called()

    def test_invalid_prices(self):
        self.report["prices"][0]["max"] = 10
        self.send(text="bad report")
        self.assertNotIn("reply_markup", self.call.call_args.kwargs)
        self.cards.assert_not_called()
        self.publish.assert_not_called()

    def test_unverified_image_can_only_retry(self):
        self.image.side_effect = [ValueError("mismatch"), self.report]
        with patch.object(tg.Bot, "image", return_value=("encoded", "sheet.png")):
            self.send(document={"file_id": "source"})
            buttons = self.call.call_args.kwargs["reply_markup"]["inline_keyboard"][0]
            self.assertEqual([b["text"] for b in buttons], ["Re-parse"])
            retry = buttons[0]["callback_data"]
            self.send(button=retry.replace("retry:", "publish:"))
            self.cards.assert_not_called()
            self.publish.assert_not_called()
            self.send(button=retry)
            new_buttons = self.call.call_args.kwargs["reply_markup"]["inline_keyboard"][0]
            self.assertTrue(new_buttons[0]["callback_data"].startswith("publish:"))
            self.send(button=retry)
            self.assertEqual(self.image.call_count, 2)
            self.cards.assert_not_called()
            self.publish.assert_not_called()

    def test_demo_cannot_publish(self):
        self.send(text="/test")
        buttons = self.call.call_args.kwargs["reply_markup"]["inline_keyboard"][0]
        self.assertEqual(len(buttons), 1)
        self.send(button=buttons[0]["callback_data"].replace("discard:", "publish:"))
        self.cards.assert_not_called()
        self.publish.assert_not_called()

    def test_cleanup(self):
        self.records.files["old"] = {"cleanup_at": 0}
        self.draft()
        self.assertNotIn("old", self.records.files)
