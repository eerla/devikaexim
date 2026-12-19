"""Render approved quotes for the approving admin, without external image services."""
from datetime import datetime
from io import BytesIO
from pathlib import Path
import json
import os

from PIL import Image, ImageDraw, ImageFont
import qrcode
import httpx

URL = "https://devikaexim.in/guntur-chilli-price-today.html"
CREAM, INK, RED, GREEN = "#fffaf0", "#201d18", "#b82e1a", "#183e30"
ROWS = 8


def font(size, bold=False, serif=False):
    if os.name == "nt":
        name = ("georgiab" if bold else "georgia") if serif else ("arialbd" if bold else "arial")
        return ImageFont.truetype(name + ".ttf", size)
    name = "DejaVuSerif" if serif else "DejaVuSans"
    return ImageFont.truetype(name + ("-Bold" if bold else "") + ".ttf", size)


def render_cards(report):
    date = datetime.strptime(report["report_date"], "%d.%m.%Y").strftime("%d %b %Y")
    rows = report["prices"]
    if not 1 <= len(rows) <= 60:
        raise ValueError("Unexpected quote count")
    count = (len(rows) + ROWS - 1) // ROWS
    with Image.open(Path(__file__).with_name("logo-no-bg.png")) as source:
        logo = source.convert("RGBA")
        logo.thumbnail((84, 84))
    qr = qrcode.QRCode(box_size=4, border=4)
    qr.add_data(URL + "?utm_source=market_card&utm_medium=qr")
    code = qr.make_image().convert("RGB")
    cards = []
    for page in range(count):
        card = Image.new("RGB", (1080, 1350), CREAM)
        draw = ImageDraw.Draw(card)

        def text(x, y, value, size, color=INK, bold=False, serif=False, right=False, width=970):
            face = font(size, bold, serif)
            while draw.textlength(value, font=face) > width and size > 20:
                size -= 2
                face = font(size, bold, serif)
            if draw.textlength(value, font=face) > width:
                raise ValueError("Quote label too long to print accurately")
            draw.text((x, y), value, font=face, fill=color, anchor="rm" if right else "lm")

        card.paste(logo, (48, 29), logo)
        text(146, 72, "Devika Exim", 44, GREEN, True, True)
        text(1022, 72, date, 34, RED, True, right=True)
        text(54, 172, "Guntur chilli prices", 75, INK, True, True)
        text(58, 246, "MIRCHI YARD    /    INR PER QUINTAL", 29, RED, True)
        text(1022, 246, f"{page+1} / {count}", 29, RED, True, right=True)
        draw.rounded_rectangle((48, 296, 1032, 372), radius=14, fill=GREEN)
        text(72, 334, "Lot", 28, CREAM, True)
        text(217, 334, "Variety & grade", 28, CREAM, True)
        text(1004, 334, "Market rate", 28, CREAM, True, right=True)
        for i, row in enumerate(rows[page*ROWS:(page+1)*ROWS]):
            y = 420 + i*91
            lo, hi = row["min"], row["max"]
            value = f"{lo:,}" if lo == hi else f"{lo:,} – {hi:,}"
            text(72, y, row["category"], 27, RED, True, width=130)
            note = row.get("note")
            text(217, y-12 if note else y, row["variety"], 32, INK, True, width=440)
            if note:
                text(217, y+22, note, 23, GREEN, width=440)
            text(1004, y, value, 34, GREEN, True, right=True, width=325)
            draw.line((54, y+43, 1026, y+43), fill="#dcd4c6", width=2)
        draw.rectangle((0, 1124, 1080, 1350), fill=GREEN)
        text(56, 1180, "devikaexim.in", 47, CREAM, True, True)
        text(56, 1242, "Scan for latest rates & wholesale enquiries", 29, CREAM, width=750)
        text(56, 1295, "Indicative rates only  •  1 quintal = 100 kg", 25, "#cfddce")
        card.paste(code, (1030-code.width, 1237-code.height//2))
        output = BytesIO()
        card.save(output, format="PNG")
        cards.append(output.getvalue())
    return cards


def deliver(token, owner, report):
    cards = render_cards(report)
    caption = (f"Guntur chilli market · {report['report_date']} · INR per quintal\n"
               "Indicative rates. Contact Devika Exim for a wholesale quote.\n" +
               URL + "?utm_source=telegram&utm_medium=social&utm_campaign=market_report")
    payload = {"chat_id": str(owner)}
    if len(cards) == 1:
        method = "sendPhoto"
        files = {"photo": ("guntur.png", cards[0], "image/png")}
        payload["caption"] = caption
    else:
        method = "sendMediaGroup"
        files = {f"card{i}": (f"guntur-{i+1}.png", data, "image/png") for i, data in enumerate(cards)}
        media = [{"type": "photo", "media": "attach://" + key} for key in files]
        media[0]["caption"] = caption
        payload["media"] = json.dumps(media)
    response = httpx.post(f"https://api.telegram.org/bot{token}/{method}",
                          data=payload, files=files, timeout=15)
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError("Telegram rejected the report cards")
    messages = result["result"] if len(cards) > 1 else [result["result"]]
    if len(messages) != len(cards) or not all(m.get("photo") for m in messages):
        raise RuntimeError("Incomplete card delivery")
    print(f"Telegram accepted {len(cards)} market cards for {report['report_date']} ({len(report['prices'])} prices)", flush=True)
