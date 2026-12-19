from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import patch

from PIL import Image
from api import market_cards


class CardTest(TestCase):
    @patch.object(market_cards.httpx, "post")
    def test_private_album_and_single_photo(self, post):
        for size in (1, 8, 9, 22, 60):
            with self.subTest(size=size):
                post.reset_mock()
                photos = [{"photo": [{"width": 1080}]}] * ((size + 7) // 8)
                post.return_value.json.return_value = {"ok": True, "result": photos[0] if size <= 8 else photos}
                report = {"report_date": "17.12.2026", "prices": [
                    {"category": "NON AC", "variety": f"TEJA GENERAL MARKET {i}",
                     "note": "Some lots", "min": 17500, "max": 19500} for i in range(size)]}
                market_cards.deliver("test", 12, report)
                post.assert_called_once()
                kwargs = post.call_args.kwargs
                self.assertEqual(kwargs["data"]["chat_id"], "12")
                self.assertEqual(len(kwargs["files"]), (size + 7) // 8)
                if size > 8:
                    album = json.loads(kwargs["data"]["media"])
                    self.assertEqual([item["media"] for item in album],
                                     ["attach://" + key for key in kwargs["files"]])
                    self.assertIn(report["report_date"], album[0]["caption"])
                else:
                    self.assertIn("photo", kwargs["files"])
                for _, data, _ in kwargs["files"].values():
                    with Image.open(BytesIO(data)) as image:
                        self.assertEqual(image.size, (1080, 1350))
                        image.verify()
