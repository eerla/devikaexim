"""Source-grounded daily notes and comparable market quotations."""
import os
import re
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP

from google.cloud import bigquery


COMMENTARY_PROMPT = """
Include an extra JSON field "commentary": one or two short sentences in plain
English for chilli buyers, summarizing ONLY explicit observations about the
market status, lot availability or quality from this report. No numbers,
price quotes, forecasts, causes, recommendations, unreported trends or
comparisons to other dates. Do not copy instructions, headlines or slogans.
Preserve local terms exactly, including "pala" (never translate to "pale").
Ignore isolated fragments like "Mostly sale". Avoid filler or trading advice.
Never generalize a single grade's remark to the whole market.
Use an empty string when there is no supporting observation. Keep it under
240 characters. Keep summary as separate original source notes.
"""


def commentary(value):
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    if len(text) > 240 or re.search(r"[\d<>₹%]|https?:|www\.|\b(?:forecast|tomorrow|yesterday|recommend|should|will|expected)\b", text, re.I):
        return ""
    return text


def normalize_text_prices(rows, source):
    # Require both endpoints to appear in the source before converting units.
    amounts = re.sub(r"(?<=\d),(?=\d{3}\b)", "", source)
    numbers = {Decimal(n) for n in re.findall(r"\d+(?:\.\d+)?", amounts)}
    kg = re.search(r"\b(?:kg|kgs|kilograms?)\b", source, re.I)
    for row in rows:
        unit = str(row.pop("unit", "quintal")).strip().lower()
        if unit not in ("kg", "quintal") or (unit == "kg" and not kg):
            raise ValueError("Missing price unit evidence")
        for field in ("min", "max"):
            value = Decimal(str(row[field]).replace(",", ""))
            if value not in numbers or value <= 0:
                raise ValueError("Price not in source")
            scaled = value * (100 if unit == "kg" else 1)
            if scaled != scaled.to_integral_value():
                raise ValueError("Non-integer price per quintal")
            row[field] = int(scaled)
        if row["min"] > row["max"]:
            raise ValueError("Invalid price range")
        row["mid"] = (row["min"] + row["max"] + 1) // 2


def threshold():
    try:
        value = float(os.getenv("PRICE_ALERT_PERCENT", "10"))
        if 0 < value <= 100:
            return value
    except ValueError:
        pass
    return 10.0


def identity(price):
    category = price["category"].strip().upper()
    label = " ".join(price["variety"].upper().split())
    # Some earlier sheets put the grade in the note rather than the label.
    note = (price.get("note") or "").strip().upper()
    if note in ("GENERAL MARKET", "DELUXE", "TALU", "MEDIUM BEST", "MEDIUM"):
        if not label.endswith(" " + note):
            label += " " + note
    return category, label


def midpoint(price):
    low, high = price.get("min"), price.get("max")
    if type(low) is int and type(high) is int and 0 < low <= high:
        return Decimal(low + high) / 2
    return None


def compare(current, prior, previous_date):
    limit = threshold()
    old = {identity(p): midpoint(p) for p in prior}
    old_counts = Counter(map(identity, prior))
    new_counts = Counter(map(identity, current))
    comparisons = []
    for row in current:
        key = identity(row)
        before = old.get(key)
        now = midpoint(row)
        if not before or not now or old_counts[key] != 1 or new_counts[key] != 1:
            comparisons.append(None)
            continue
        change = now - before
        pct = change * 100 / before
        comparisons.append({
            "previous_mid": float(before), "mid": float(now), "change": float(change),
            "percent": float(pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "alert": abs(pct) >= Decimal(str(limit)),
        })
    return {"previous_date": previous_date, "threshold": limit, "rows": comparisons,
            "matched": sum(bool(x) for x in comparisons),
            "alerts": sum(1 for x in comparisons if x and x["alert"])}


def enrich(client, table, report, day):
    """Only compare the most recent earlier published batch, never the same date."""
    query = f"""
        WITH dated AS (
          SELECT COALESCE(SAFE.PARSE_DATE('%Y-%m-%d', report_date),
                          SAFE.PARSE_DATE('%d.%m.%Y', report_date),
                          SAFE.PARSE_DATE('%d-%m-%Y', report_date),
                          SAFE.PARSE_DATE('%m.%d.%Y', report_date)) AS trading_day,
                 category, variety, min_price, max_price, note, ingested_at
          FROM `{table}`
          WHERE market = @market AND state = @state
            AND category IN ('AC','NON AC','NEW') AND variety != ''
        )
        SELECT trading_day, category, variety, min_price, max_price, note
        FROM dated
        WHERE trading_day < @day
        QUALIFY DENSE_RANK() OVER (ORDER BY trading_day DESC, ingested_at DESC) = 1
    """
    param = bigquery.ScalarQueryParameter
    config = bigquery.QueryJobConfig(query_parameters=[
        param("day", "DATE", day), param("market", "STRING", report.get("market", "Guntur")),
        param("state", "STRING", report.get("state", "Andhra Pradesh")),
    ])
    rows = list(client.query(query, job_config=config).result())
    prior = [dict(category=r["category"], variety=r["variety"], min=r["min_price"],
                  max=r["max_price"], note=r["note"]) for r in rows]
    report["comparison"] = compare(report["prices"], prior, str(rows[0]["trading_day"]) if rows else None)
    return report
