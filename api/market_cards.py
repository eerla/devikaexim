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
ROWS = 24


def font(size, bold=False, serif=False):
    if os.name == "nt":
        name = ("georgiab" if bold else "georgia") if serif else ("arialbd" if bold else "arial")
        return ImageFont.truetype(name + ".ttf", size)
    name = "DejaVuSerif" if serif else "DejaVuSans"
    return ImageFont.truetype(name + ("-Bold" if bold else "") + ".ttf", size)


def instagram_caption(report):
    """Only use figures and variety tags supported by the approved quotes."""
    rows = report["prices"]
    names = {p["variety"].strip().upper() for p in rows}
    tags = ["#GunturMirchiYard", "#DryRedChilli", "#ChilliPrices"]
    for name, tag in (("TEJA", "#TejaChilli"), ("BYADGI", "#ByadgiChilli"),
                      ("334", "#SannamChilli"), ("341", "#Guntur341")):
        if any(name in variety.replace("/", " ").split() for variety in names):
            tags.append(tag)
            break
    tags.append("#DevikaExim")
    lines = [f"🌶️ Guntur chilli market | {report['report_date']}", ""]
    highlights = []
    for name, display in (("TEJA", "Teja"), ("334/S10", "334/S10"), ("341", "341"),
                          ("355 BYADGI", "355 Byadgi"), ("BYADGI", "Byadgi"), ("ARMOUR", "Armour")):
        matches = [row for row in rows if row["category"] == "AC"
                   and row["variety"].strip().upper() == name and not row.get("note")]
        if len(matches) == 1:
            highlights.append(f"{display}  {price(matches[0], '₹')}")
    if highlights:
        lines.extend(["AC prices per quintal", *highlights[:3], ""])
    lines += ["Prices vary by grade and lot. These are indicative market rates.",
              "", "Need a bulk or export quote? DM Devika Exim with the variety, quantity and delivery location.",
              "", "Full market report and price history at devikaexim.in", "", " ".join(tags)]
    return "\n".join(lines)


def price(row, prefix=""):
    lo, hi = row["min"], row["max"]
    return f"{prefix}{lo:,}" if lo == hi else f"{prefix}{lo:,}–{prefix}{hi:,}"


def render_cards(report):
    try:
        return _render(report, ROWS)
    except LabelTooLong:
        # Give unusually long grade names and notes the full card width.
        return _render(report, 12)


class LabelTooLong(ValueError):
    pass


def _render(report, capacity):
    date = datetime.strptime(report["report_date"], "%d.%m.%Y").strftime("%d %b %Y")
    rows = report["prices"]
    if not 1 <= len(rows) <= 60:
        raise ValueError("Unexpected quote count")
    count = (len(rows) + capacity - 1) // capacity
    per_page = (len(rows) + count - 1) // count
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
                raise LabelTooLong("Quote label too long to print accurately")
            draw.text((x, y), value, font=face, fill=color, anchor="rm" if right else "lm")

        card.paste(logo, (32, 10), logo)
        text(125, 51, "Devika Exim", 41, GREEN, True, True)
        text(1034, 51, date, 36, RED, True, right=True)
        text(44, 131, "Guntur chilli prices", 68, INK, True, True)
        draw.rectangle((0, 186, 1080, 243), fill=GREEN)
        text(44, 214, "MIRCHI YARD", 28, CREAM, True)
        text(1034, 214, "INR PER QUINTAL", 28, CREAM, True, right=True)
        if count > 1:
            text(500, 214, f"{page+1} / {count}", 26, CREAM, True)
        batch = rows[page*per_page:(page+1)*per_page]
        columns = 2 if len(batch) > 12 else 1
        height = min(136, 860 // ((len(batch) + columns - 1) // columns))
        width = 508 if columns == 2 else 1016
        top = 250 + (860 - height * ((len(batch) + columns - 1) // columns)) // 2
        if columns == 2:
            draw.line((540, 261, 540, 1104), fill="#d6cbb7", width=2)
        for i, row in enumerate(batch):
            x = 32 + (i % columns)*width
            y = top + (i // columns)*height
            center = y + height//2
            if row["category"] == "NEW":
                draw.rectangle((x+5, y, x+width-5, y+height-1), fill="#e4efde")
            badge = 110 if row["category"] == "NON AC" else 72
            note = row.get("note") or ""
            if columns == 2:
                text(x+16, center-17, row["category"], 24, RED, True, width=badge-10)
                text(x+badge+16, center-17, row["variety"], 28, INK, True, width=width-badge-30)
                text(x+16, center+16, price(row), 34, GREEN, True, width=285 if note else 460)
                if note:
                    text(x+width-16, center+16, note, 23, RED, right=True, width=175)
            else:
                text(x+16, center, row["category"], 27, RED, True, width=badge-6)
                text(x+badge+28, center-14 if note else center, row["variety"], 34, INK, True, width=530)
                if note:
                    text(x+badge+28, center+17, note, 24, RED, width=530)
                text(x+width-16, center, price(row), 36, GREEN, True, right=True, width=315)
            draw.line((x+14, y+height, x+width-14, y+height), fill="#dcd4c6", width=2)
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
    caption = instagram_caption(report)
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
    if messages[0].get("caption") != caption:
        raise RuntimeError("Telegram did not confirm the complete caption")
    print(f"Telegram accepted {len(cards)} market cards for {report['report_date']} "
          f"({len(report['prices'])} prices), Instagram caption verified", flush=True)
