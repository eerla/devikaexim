from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import patch

from PIL import Image
from api import market_cards


class CardTest(TestCase):
    def test_instagram_caption(self):
        row = {"category": "AC", "variety": "TEJA", "min": 17000, "max": 19500}
        report = {"report_date": "17.12.2026", "prices": [row]}
        caption = market_cards.instagram_caption(report)
        self.assertIn("₹17,000–₹19,500", caption)
        self.assertIn("#TejaChilli", caption)
        self.assertLess(len(caption), 1024)
        row.update(variety="BYADGI")
        caption = market_cards.instagram_caption(report)
        self.assertIn("#ByadgiChilli", caption)
        self.assertNotIn("Teja", caption)
        row.update(variety="TEJA", category="NEW")
        self.assertNotIn("AC prices", market_cards.instagram_caption(report))

    def test_all_prices_drawn_once(self):
        report = {"report_date": "17.12.2026", "prices": [
            {"category": "AC", "variety": f"LOT {i}", "min": 17000+i, "max": 19500+i}
            for i in range(22)]}
        with patch.object(market_cards.ImageDraw.ImageDraw, "text", autospec=True) as draw:
            self.assertEqual(len(market_cards.render_cards(report)), 1)
            printed = [call.args[2] for call in draw.call_args_list]
            for row in report["prices"]:
                self.assertEqual(printed.count(row["variety"]), 1)
                self.assertEqual(printed.count(market_cards.price(row)), 1)


    @patch.object(market_cards.httpx, "post")
    def test_private_album_and_single_photo(self, post):
        for size in (1, 8, 12, 13, 22, 24, 25, 60):
            with self.subTest(size=size):
                post.reset_mock()
                photos = [{"photo": [{"width": 1080}]}] * ((size + 23) // 24)
                post.return_value.json.return_value = {"ok": True, "result": photos[0] if size <= 24 else photos}
                report = {"report_date": "17.12.2026", "prices": [
                    {"category": "NON AC", "variety": f"TEJA {i}",
                     "note": "Some lots", "min": 17500, "max": 19500} for i in range(size)]}
                photos[0]["caption"] = market_cards.instagram_caption(report)
                market_cards.deliver("test", 12, report)
                post.assert_called_once()
                kwargs = post.call_args.kwargs
                self.assertEqual(kwargs["data"]["chat_id"], "12")
                self.assertEqual(len(kwargs["files"]), (size + 23) // 24)
                if size > 24:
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
