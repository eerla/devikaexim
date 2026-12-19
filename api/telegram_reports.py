"""Private Telegram report review. No writes to price tables before approval."""
import base64
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import HTTPException
from google.api_core.exceptions import AlreadyExists, GoogleAPICallError
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from pydantic import BaseModel, Field, PositiveInt

if __package__:
    from . import market_cards
else:
    import market_cards

LIMIT = 8 * 1024 * 1024
IST = timezone(timedelta(hours=5, minutes=30))


class Price(BaseModel):
    category: str
    variety: str
    min: PositiveInt
    max: PositiveInt
    mid: PositiveInt | None = None
    note: str | None = None


class Report(BaseModel):
    report_date: str
    market: str = "Guntur"
    state: str = "Andhra Pradesh"
    arrivals: dict[str, str | int] = Field(default_factory=dict)
    prices: list[Price] = Field(min_length=1, max_length=60)
    summary: list[str] = Field(default_factory=list)
    market_status: str = ""
    commentary: str = ""
    matched_prices: int | None = None


def preview(raw):
    report = Report.model_validate(raw)
    day = datetime.strptime(report.report_date, "%d.%m.%Y").date()
    if day > datetime.now(IST).date() or (report.market, report.state) != ("Guntur", "Andhra Pradesh"):
        raise ValueError("Unexpected date or market")
    lines = [f"Guntur · {report.report_date} · ₹ per quintal", report.market_status]
    lines.extend(f"{k}: {v}" for k, v in report.arrivals.items())
    changes = raw.get("comparison") or {}
    comparisons = changes.get("rows", [])
    if report.commentary:
        lines.append(f"AI commentary · {report.commentary}")
    if changes.get("previous_date"):
        lines.append(f"Midpoints vs {changes['previous_date']} · {changes['matched']} comparable")
        if changes["alerts"]:
            lines.append(f"⚠ {changes['alerts']} moves of {changes['threshold']:g}% or more. Verify flagged rows.")
    else:
        lines.append("Previous trading day comparison unavailable.")
    for i, p in enumerate(report.prices):
        if (p.category not in ("AC", "NON AC", "NEW") or not p.variety.strip()
                or p.min > p.max or (p.mid is not None and not p.min <= p.mid <= p.max)):
            raise ValueError("Invalid price range")
        amount = f"{p.min:,}" if p.min == p.max else f"{p.min:,}–{p.max:,}"
        row = f"{p.category} · {p.variety}: {amount}"
        if p.mid is not None and p.min != p.max:
            row += f" (mid {p.mid:,})"
        change = comparisons[i] if i < len(comparisons) else None
        if change:
            if change["alert"]:
                row = "⚠ " + row
            row += f" · {change['percent']:+g}%"
        lines.append(row + (f" · {p.note}" if p.note else ""))
    lines.extend(report.summary)
    if report.matched_prices:
        if report.matched_prices != len(report.prices):
            raise ValueError("Price count mismatch")
        lines.append(f"Two readings matched · {report.matched_prices} price rows")
    lines.append("Check date, units and prices. Expires in 30 minutes.")
    text = "\n".join(lines)
    if any(len(line.encode("utf-16-le")) > 7400 for line in lines) or any(
        ord(c) < 32 and c != "\n" or c in "\u202e\u202d" for c in text
    ):
        raise ValueError("Cannot display full report")
    return report.model_dump(), text


def send_preview(bot, body, **options):
    # Keep approval buttons on the last part, after all prices and warnings.
    chunk = ""
    for line in body.splitlines():
        if len((chunk + line).encode("utf-16-le")) > 8000:
            bot.send(chunk.rstrip())
            chunk = ""
        chunk += line + "\n"
    bot.send(chunk.rstrip(), **options)


class Drafts:
    def __init__(self, database, owner):
        client = firestore.Client(database=database)
        self.records = client.collection("telegram_reports")
        self.prefix = f"{owner}-"

    def create(self, key, data):
        # Firestore create is atomic across Cloud Run instances. Never overwrite a decision.
        try:
            self.records.document(self.prefix + key).create({
                **data, "cleanup_at": data.get("expires", time.time() + 86400)
            })
            return True
        except AlreadyExists:
            return False

    def read(self, key):
        return self.records.document(self.prefix + key).get().to_dict()

    def cleanup(self):
        # Expiry is enforced independently even if no further requests arrive.
        try:
            old = self.records.where(filter=FieldFilter("cleanup_at", "<=", time.time()))
            for snapshot in old.limit(12).stream():
                snapshot.reference.delete()
        except GoogleAPICallError as exc:
            print("Telegram cleanup deferred:", type(exc).__name__)


class Bot:
    def __init__(self, token, owner):
        self.token = token
        self.owner = owner

    def call(self, method, **payload):
        r = httpx.post(f"https://api.telegram.org/bot{self.token}/{method}", json=payload, timeout=10)
        r.raise_for_status()
        return r.json()["result"]

    def send(self, text, **options):
        self.call("sendMessage", chat_id=self.owner, text=text,
                  link_preview_options={"is_disabled": True}, **options)

    def image(self, file):
        if file.get("file_size", 0) > LIMIT:
            raise ValueError("Oversize")
        path = self.call("getFile", file_id=file["file_id"])["file_path"]
        with httpx.stream("GET", f"https://api.telegram.org/file/bot{self.token}/{path}", timeout=15) as r:
            r.raise_for_status()
            data = bytearray()
            for chunk in r.iter_bytes():
                data.extend(chunk)
                if len(data) > LIMIT:
                    raise ValueError("Oversize")
        if data.startswith(b"\xff\xd8\xff"):
            name = "report.jpg"
        elif data.startswith(b"\x89PNG\r\n\x1a\n"):
            name = "report.png"
        elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            name = "report.webp"
        else:
            raise ValueError("Unsupported image")
        return base64.b64encode(data).decode("ascii"), name


def receive(message, bot, drafts, parse_text, parse_image, inspect_report):
    text = message.get("text", "").strip()
    photo = (message.get("photo") or [message.get("document")])[-1]
    if message.get("media_group_id"):
        return bot.send("Please send one complete report as a single image or text message.")
    demo = text == "/test"
    if demo:
        text = "Guntur, 17.12.2024. AC TEJA Rs 12000 to 14000 per quintal. Market steady."
    elif text.startswith("/") or not (text or photo):
        return bot.send("Forward a price report as text or a single JPEG, PNG or WebP image up to 8 MB.")
    key = secrets.token_hex(12)
    try:
        raw = parse_image(*bot.image(photo)) if photo else parse_text(text)
        report, body = preview(raw)
    except Exception as exc:
        print("Telegram report extraction failed:", type(exc).__name__)
        if photo:
            drafts.create(key, {"file_id": photo["file_id"], "expires": time.time() + 1800})
            return bot.send("Could not verify all image rows. Retry or send a clearer image. Nothing published.",
                            reply_markup={"inline_keyboard": [[{"text": "Re-parse", "callback_data": "retry:" + key}]]})
        return bot.send("Could not verify this report. Check the date, prices and image quality or use the admin parser. Nothing published.")
    try:
        plan = {"action": "demo"} if demo else inspect_report(report)
    except Exception as exc:
        print("Report comparison failed:", type(exc).__name__)
        return bot.send("Could not verify this report against existing prices. Check grades and retry. Nothing published.")
    action = plan["action"]
    if action == "duplicate":
        return send_preview(bot, body + "\nAlready published. No changes made.")
    if not drafts.create(key, {"report": report, "plan": plan, "file_id": photo["file_id"] if photo else None, "demo": demo, "expires": time.time() + 1800}):
        raise RuntimeError("Draft conflict")
    buttons = [{"text": "Discard", "callback_data": "discard:" + key}]
    if demo:
        body = "TEST ONLY · Publishing disabled\n" + body.split("Check date, units")[0]
    elif action == "replace":
        body += (f"\nReplace this date’s report? {plan['previous_count']} existing price rows → "
                 f"{plan['new_count']} proposed. Omitted prices will be removed.")
        buttons.insert(0, {"text": "Replace report", "callback_data": "replace:" + key})
    else:
        buttons.insert(0, {"text": "✅ Publish", "callback_data": "publish:" + key})
    if photo:
        buttons.insert(1, {"text": "Re-parse", "callback_data": "retry:" + key})
    send_preview(bot, body, reply_markup={"inline_keyboard": [buttons]})


def decide(callback, bot, drafts, publish, parse_image, inspect_report):
    match = re.fullmatch(r"(publish|replace|discard|retry):([0-9a-f]{24})", callback.get("data", ""))
    if not match:
        return
    action, key = match.groups()
    try:
        bot.call("answerCallbackQuery", callback_query_id=callback["id"])
    except httpx.HTTPError:
        pass
    draft = drafts.read(key)
    if not draft or draft["expires"] <= time.time():
        return bot.send("Draft unavailable or expired. Forward the report again.")
    if action == "retry" and not draft.get("file_id"):
        return
    plan = draft.get("plan", {})
    if action in ("publish", "replace") and (
            draft.get("demo") or not draft.get("report") or action != plan.get("action")
            or not plan.get("version")):
        return bot.send("No valid approval for this action. Send a fresh report.")
    if not drafts.create(key + ".decision", {"action": action}):
        return bot.send("Already handled or in progress. No additional action taken.")
    if action == "retry":
        return receive({"document": {"file_id": draft["file_id"]}}, bot, drafts, None, parse_image, inspect_report)
    make_cards = False
    if action == "discard":
        result = "Discarded. No prices published."
    else:
        try:
            saved = publish(draft["report"], expected=plan["version"])
            if saved.get("action") == "duplicate":
                result = "Already published. No changes made."
            else:
                make_cards = True
                verb = "Replaced report with" if action == "replace" else "Published"
                result = f"{verb} {saved['prices_count']} prices for {saved['report_date']}."
        except HTTPException as exc:
            result = ("Report changed or another publication is in progress. Review a fresh preview."
                      if exc.status_code == 409 else "Could not confirm publication. Check the live report before retrying.")
        except Exception as exc:
            print("Telegram publish outcome uncertain:", type(exc).__name__)
            result = "Could not confirm publication. Check BigQuery before retrying. Some rows may have been written."
    try:
        bot.call("editMessageReplyMarkup", chat_id=bot.owner,
                 message_id=callback["message"]["message_id"], reply_markup={"inline_keyboard": []})
    except httpx.HTTPError:
        pass
    bot.send(result)
    if make_cards:
        try:
            market_cards.deliver(bot.token, bot.owner, draft["report"])
        except Exception as exc:
            print("Market card delivery failed:", type(exc).__name__)
            bot.send("Prices are saved. Card delivery could not be confirmed. Do not publish again.")


def handle(secret, update, parse_text, parse_image, publish, inspect_report, latest):
    expected = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    database = os.getenv("TELEGRAM_FIRESTORE_DATABASE", "").strip()
    admins = {x.strip() for x in os.getenv("TELEGRAM_ADMIN_IDS", "").split(",") if x.strip().isdigit()}
    if not expected or not token or not database or not admins:
        raise HTTPException(404)
    if not secrets.compare_digest(secret.encode(), expected.encode()):
        raise HTTPException(403)
    callback = update.get("callback_query")
    event = callback or update.get("message") or {}
    message = callback.get("message", {}) if callback else event
    owner = event.get("from", {}).get("id")
    chat = message.get("chat", {})
    if (str(owner) not in admins or chat.get("type") != "private" or chat.get("id") != owner
            or not isinstance(update.get("update_id"), int)):
        return {"ok": True}
    # Telegram may deliver pending updates immediately after webhook registration.
    if message.get("date", 0) < int(os.getenv("TELEGRAM_ACTIVE_FROM", "0")):
        return {"ok": True}
    try:
        bot = Bot(token, owner)
        drafts = Drafts(database, owner)
        drafts.cleanup()
        if callback:
            decide(callback, bot, drafts, publish, parse_image, inspect_report)
        elif drafts.create("update-" + str(update["update_id"]), {"received": time.time()}):
            if message.get("text", "").strip() == "/cards":
                # A private resend reads the published feed, never the parser or writer.
                try:
                    report = latest()
                    day = datetime.fromisoformat(report["report_date"]).strftime("%d.%m.%Y")
                    market_cards.deliver(bot.token, owner, {**report, "report_date": day})
                except Exception as exc:
                    print("Market card resend failed:", type(exc).__name__)
                    bot.send("Unable to confirm card delivery. No prices changed.")
            else:
                receive(message, bot, drafts, parse_text, parse_image, inspect_report)
    except Exception as exc:
        # HTTP errors may include bot credentials. Never print URLs or bodies.
        print("Telegram webhook failed:", type(exc).__name__)
        raise HTTPException(503, "Telegram processing unavailable") from None
    return {"ok": True}
