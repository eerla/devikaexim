import ast
import asyncio
import os
from html import escape
import re
import json
import time
from datetime import datetime
from typing import Optional, List, Dict, Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from google.auth import exceptions as google_errors
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from starlette.middleware.base import BaseHTTPMiddleware

from google.cloud import bigquery

from dotenv import load_dotenv
load_dotenv()  # Load .env file into environment
try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

# ─── Config ───────────────────────────────────────────────────────────────────

PROJECT_ID = os.getenv("GCP_PROJECT_ID", "devikaexim")
DATASET_ID = os.getenv("BQ_DATASET", "market")
TABLE_ID = os.getenv("BQ_TABLE", "chilli_prices")
CHILLI_PRICES_VIEW = "chilli_prices_clean"
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

# ─── Simple in-memory cache ──────────────────────────────────────────────────

_cache: Dict[str, Dict[str, Any]] = {}

def cache_get(key: str, ttl_seconds: int) -> Any:
    entry = _cache.get(key)
    if not entry:
        return None
    if time.time() - entry['ts'] > ttl_seconds:
        del _cache[key]
        return None
    return entry['val']

def cache_set(key: str, val: Any) -> None:
    _cache[key] = {'val': val, 'ts': time.time()}

def cache_clear_prefix(prefix: str) -> None:
    for k in list(_cache.keys()):
        if k.startswith(prefix):
            del _cache[k]

# ─── BigQuery client ──────────────────────────────────────────────────────────

def get_bq_client() -> bigquery.Client:
    return bigquery.Client(project=PROJECT_ID)

# ─── Parser (ported from admin-parser JS) ─────────────────────────────────────

VARIANT_MAP = {
    'teja': 'TEJA', 'teja fatki': 'TEJA FATKI', '341': '341',
    '341 deshawali': '341 DESHAWALI', 'armour': 'Armour', 'armoor': 'Armour',
    'armoor (top gun)': 'Armour (Top Gun)', '334': '334', '334 s.10': '334 S.10',
    'shark & sharp': 'Shark & Sharp', 'shark': 'Shark',
    'syngenta ballary': 'Syngenta ballary', 'syngenta desavali': 'Syngenta desavali',
    'syzinta byadgi': 'Syngenta ballary', 'romi': 'ROMI', 'romi 26': 'ROMI 26',
    'no.5': 'NO 5', 'no 5': 'NO 5', '2043': '2043', 'dd': 'DD',
    'bullet': 'Bullet', 'bangaram': 'Bangaram', '355 byadgi': '355 byadgi',
    'classic': 'Classic', 'fatki': 'FATKI', 'deluxe': 'DELUXE',
}

HISTORICAL_VARIETY_MAP = {
    'TEJA': 'Teja',
    '341': '341',
    'ARMOUR': 'Armoor',
    'ARMOUR (TOP GUN)': 'Armoor',
    '334': '334/Sannam',
    '334 S.10': '334/S10',
    'SHARK': '334/Sannam',
    'SHARK & SHARP': '334/Sannam',
    'SYNGENTA BALLARY': '334/Sannam',
    'SYNGENTA DESAVALI': '334/Sannam',
    'BYADGI': 'Byadgi',
    '355 BYADGI': 'Byadgi',
    'DD': 'DD',
    'BULLET': 'BULLET',
    'BANGARAM': 'BANGARAM',
    'ROMI': 'ROMI',
    'NO 5': 'NO 5',
    '2043': '2043',
    'FATKI': 'FATKI',
    'SEED': 'Seed',
    'GANESH ARMOUR': 'Armoor',
}

def normalize_variety(raw: str) -> str:
    lower = raw.lower().strip()
    return VARIANT_MAP.get(lower, raw.strip().upper())


def parse_price_range(text: str) -> Optional[Dict[str, Any]]:
    cleaned = re.sub(r'[^\d/]', '', text).strip()
    parts = [int(p.strip()) for p in cleaned.split('/') if p.strip().isdigit()]
    if not parts:
        return None
    if len(parts) == 1:
        return {'min': parts[0], 'max': parts[0]}
    if len(parts) == 2:
        return {'min': min(parts), 'max': max(parts)}
    sorted_parts = sorted(parts)
    return {'min': sorted_parts[0], 'max': sorted_parts[-1], 'mid': sorted_parts[1]}


def detect_category(line: str) -> str:
    upper = line.upper()
    if 'NON AC' in upper or 'NONAC' in upper:
        return 'NON AC'
    if 'AC ' in upper or 'A/C' in upper:
        return 'AC'
    return 'AC'


def extract_note(line: str) -> Optional[str]:
    notes = [
        'Deluxe Qlts not available', 'No Deluxe',
        'Deluxe Less Qlts in market', 'General market',
        'GOOD SALES VERY LESS DELUXE QUALITIES'
    ]
    lower = line.lower()
    for note in notes:
        if note.lower() in lower:
            return note
    return None


def parse_market_report(raw: str) -> Dict[str, Any]:
    lines = [l.strip() for l in raw.split('\n') if l.strip()]
    result = {
        'report_date': '',
        'market': 'Guntur',
        'state': 'Andhra Pradesh',
        'arrivals': {},
        'prices': [],
        'summary': [],
        'market_status': '',
    }

    for line in lines:
        clean = re.sub(r'^[*•💥🪷🌶️🗒️()]+', '', line).strip()
        clean = re.sub(r'[*]+$', '', clean).strip()

        if not clean or clean in ('TMPMIRCHI MARKET REPORTS', 'BHARAT'):
            continue

        if re.search(r'\d{2}[.\-]\d{2}[.\-]\d{4}', clean):
            result['report_date'] = re.search(r'\d{2}[.\-]\d{2}[.\-]\d{4}', clean).group(0)
            continue

        if re.match(r'^(ANDHRA|ANDHRA PRADESH|GUNTUR)$', clean, re.I):
            if 'ANDHRA' in clean.upper():
                result['state'] = 'Andhra Pradesh'
            if 'GUNTUR' in clean.upper():
                result['market'] = 'Guntur'
            continue

        if 'ARRIVALS' in clean.upper():
            num_match = re.search(r'([\d,]+)[/]?[\d,]*\s*bags', clean, re.I)
            num = num_match.group(1) if num_match else ''
            if re.search(r'NON.?AC', clean, re.I):
                result['arrivals']['non_ac'] = f'{num} bags approx' if num else clean
            elif re.search(r'AC', clean, re.I):
                result['arrivals']['ac'] = f'{num} bags approx' if num else clean
            continue

        if re.search(r'MARKET\s+(STEADY|WEAK|UP|DOWN)', clean, re.I):
            match = re.search(r'STEADY|WEAK|UP|DOWN', clean, re.I)
            if match:
                result['market_status'] = match.group(0)
            continue

        if '👈' in clean:
            text = clean.replace('👈', '').strip()
            if text:
                result['summary'].append(text)
            continue

        has_price_range = bool(re.search(r'[\d,]+\/[\d,]+', clean) or re.search(r'^\d+$', re.sub(r'[^\d]', '', clean)))
        if has_price_range:
            category = detect_category(clean)
            variety_raw = ''
            price_part = ''

            if ':' in clean:
                parts = clean.split(':')
                variety_raw = parts[0].strip()
                price_part = ':'.join(parts[1:]).strip()
            elif re.match(r'^[A-Za-z0-9 &().\-]+\s+\d', clean):
                m = re.match(r'^(.+?)(\s+\d.*)$', clean)
                if m:
                    variety_raw = m.group(1).strip()
                    price_part = m.group(2).strip()
                else:
                    variety_raw = clean
                    price_part = ''
            else:
                variety_raw = clean
                price_part = ''

            variety = normalize_variety(variety_raw)
            prices = parse_price_range(price_part or clean)
            note = extract_note(clean)

            is_known = variety_raw.lower() in VARIANT_MAP
            looks_like = 1 < len(variety_raw) < 30 and not re.match(
                r'^(DELUXE SOME|MOSTLY|MARKET|GOOD SALES|LESS DELUXE|TEJA DELUXE|DELUXE)$', variety_raw, re.I
            )

            if prices and variety and (is_known or looks_like):
                result['prices'].append({
                    'category': category,
                    'variety': variety,
                    **prices,
                    'note': note,
                })
            elif prices:
                result['summary'].append(clean)
            continue

        if re.match(r'^(DELUXE|MOSTLY|MARKET|TEJA DELUXE)\s', clean, re.I):
            result['summary'].append(clean)
            continue

    if not result['report_date']:
        date_match = re.search(r'(\d{2})[.\-](\d{2})[.\-](\d{4})', raw)
        if date_match:
            result['report_date'] = date_match.group(0)

    return result


# ─── BigQuery helpers ─────────────────────────────────────────────────────────

def ensure_table(client: bigquery.Client):
    dataset_ref = client.dataset(DATASET_ID)
    table_ref = dataset_ref.table(TABLE_ID)
    try:
        client.get_table(table_ref)
    except Exception:
        schema = [
            bigquery.SchemaField('report_date', 'STRING', mode='REQUIRED'),
            bigquery.SchemaField('market', 'STRING'),
            bigquery.SchemaField('state', 'STRING'),
            bigquery.SchemaField('arrivals', 'STRING'),
            bigquery.SchemaField('category', 'STRING'),
            bigquery.SchemaField('variety', 'STRING'),
            bigquery.SchemaField('min_price', 'INT64'),
            bigquery.SchemaField('max_price', 'INT64'),
            bigquery.SchemaField('mid_price', 'INT64'),
            bigquery.SchemaField('note', 'STRING'),
            bigquery.SchemaField('market_status', 'STRING'),
            bigquery.SchemaField('summary_text', 'STRING'),
            bigquery.SchemaField('ingested_at', 'TIMESTAMP', mode='REQUIRED'),
        ]
        table = bigquery.Table(table_ref, schema=schema)
        client.create_table(table)
        print(f"Created table {TABLE_ID}")


def price_rows(report):
    if report.get('market') != 'Guntur' or report.get('state') != 'Andhra Pradesh':
        raise HTTPException(422, "Only Guntur reports are supported.")
    seen = set()
    for price in report.get('prices', []):
        label = (price.get("variety") or "").strip()
        key = (price.get("category"), label.casefold())
        if not label or key in seen or key[0] not in ("AC", "NON AC", "NEW"):
            raise HTTPException(422, "Check duplicate varieties, missing grades and categories.")
        seen.add(key)
        low, high = price.get("min"), price.get("max")
        if type(low) is not int or type(high) is not int or not 0 < low <= high:
            raise HTTPException(422, "Check the price range.")
    rows_to_insert = []
    now = datetime.utcnow().isoformat()
    arrivals_str = str(report.get('arrivals', {}))
    verified = bool(report.get('matched_prices'))
    if verified and report['matched_prices'] != len(report['prices']):
        raise HTTPException(422, "Price count changed since verification.")

    if report['prices']:
        for price in report['prices']:
            rows_to_insert.append({
                'report_date': normalize_report_date(report['report_date']),
                'market': report['market'],
                'state': report['state'],
                'arrivals': arrivals_str,
                'category': price['category'],
                'variety': price['variety'],
                'min_price': price['min'],
                'max_price': price['max'],
                'mid_price': price.get('mid'),
                'note': price.get('note'),
                'market_status': report.get('market_status', ''),
                'summary_text': 'verified-image-v1' if verified else '',
                'ingested_at': now,
            })
        # Independent from source comments, prices and their duplicate signature.
        note = market_insights.commentary(report.get("commentary"))
        if note:
            rows_to_insert.append(dict(rows_to_insert[0], category="COMMENTARY", variety="",
                                       min_price=None, max_price=None, mid_price=None,
                                       note=None, summary_text=note))
        # The clean view retains one SUMMARY record per date.
        summaries = report.get('summary', [])
        if verified and summaries:
            summaries = ['\n'.join(summaries)]
        for s in summaries:
            rows_to_insert.append({
                'report_date': normalize_report_date(report['report_date']),
                'market': report['market'],
                'state': report['state'],
                'arrivals': arrivals_str,
                'category': 'SUMMARY',
                'variety': '',
                'min_price': None,
                'max_price': None,
                'mid_price': None,
                'note': None,
                'market_status': report.get('market_status', ''),
                'summary_text': s,
                'ingested_at': now,
            })
    else:
        rows_to_insert.append({
            'report_date': normalize_report_date(report['report_date']),
            'market': report['market'],
            'state': report['state'],
            'arrivals': arrivals_str,
            'category': 'REPORT',
            'variety': '',
            'min_price': None,
            'max_price': None,
            'mid_price': None,
            'note': None,
            'market_status': report.get('market_status', ''),
            'summary_text': ' | '.join(report.get('summary', [])),
            'ingested_at': now,
        })

    return rows_to_insert


def ensure_historical_table(client: bigquery.Client):
    dataset_ref = client.dataset(DATASET_ID)
    table_ref = dataset_ref.table('historical_prices')
    try:
        client.get_table(table_ref)
    except Exception:
        schema = [
            bigquery.SchemaField('date', 'DATE', mode='REQUIRED'),
            bigquery.SchemaField('variety', 'STRING', mode='REQUIRED'),
            bigquery.SchemaField('grade', 'STRING', mode='REQUIRED'),
            bigquery.SchemaField('min_price', 'INT64'),
            bigquery.SchemaField('max_price', 'INT64'),
        ]
        table = bigquery.Table(table_ref, schema=schema)
        client.create_table(table)
        print("Created table historical_prices")


def history_rows(report, *, legacy=False):
    rows_to_insert = []
    iso_date = normalize_report_date(report["report_date"])

    for price in report.get('prices', []):
        variety_raw = price.get('variety', '').strip()
        historical_variety = HISTORICAL_VARIETY_MAP.get(variety_raw)
        grade = 'Best'
        note = (price.get('note') or '').lower()
        if 'medium best' in note:
            grade = 'Medium Best'
        elif 'medium' in note:
            grade = 'Medium'
        elif not legacy and 'general market' in note:
            grade = 'General Market'
        elif 'deluxe' in note:
            grade = 'Deluxe'

        if not legacy or report.get('matched_prices'):
            # Keep distinct cultivars separate from legacy synonym mappings.
            base = variety_raw
            for suffix in ('GENERAL MARKET', 'DELUXE', 'TALU'):
                if base.endswith(' ' + suffix):
                    base = base[:-len(suffix)-1]
                    grade = suffix.title()
                    break
            historical_variety = {
                'TEJA': 'Teja', 'ARMOUR': 'Armoor', '355 BYADGI': 'Byadgi',
                'BYADGI': 'Byadgi', '334/S10': '334/S10', 'SEED': 'Seed',
                '334': '334/Sannam',
            }.get(base, base)
            if price['category'] != 'AC':
                grade = price['category'] + ' ' + grade
        if not historical_variety:
            continue
        rows_to_insert.append({
            'date': iso_date,
            'variety': historical_variety,
            'grade': grade,
            'min_price': price.get('min'),
            'max_price': price.get('max'),
        })

    return rows_to_insert


def previous_history_keys(entries, past):
    if not entries:
        return set()
    latest = [r for r in entries if r['ingested_at'] == entries[0]['ingested_at'] and r['variety']]
    previous = {
        "report_date": entries[0]["report_date"],
        "matched_prices": any(r["summary_text"] == "verified-image-v1" for r in latest),
        "prices": [dict(variety=r["variety"], category=r["category"], note=r["note"],
                        min=r["min_price"], max=r["max_price"]) for r in latest],
    }
    # Text reports previously shared several aliases. Match stored figures
    # before removing any earlier historical keys.
    old = history_rows(previous, legacy=True) + history_rows(previous)
    existing = {(r['variety'], r['grade'], r['min_price'], r['max_price']) for r in past}
    return {(r['variety'], r['grade']) for r in old
            if (r['variety'], r['grade'], r['min_price'], r['max_price']) in existing}


def write_report(client, report, *, preview=False, expected=None):
    try:
        day = datetime.strptime(normalize_report_date(report["report_date"]), "%Y-%m-%d").date()
    except (KeyError, ValueError, TypeError):
        raise HTTPException(422, "Invalid report date.") from None
    tables = (f"{PROJECT_ID}.{DATASET_ID}.{TABLE_ID}", f"{PROJECT_ID}.{DATASET_ID}.historical_prices")
    prices = price_rows(report)
    if not preview:
        ensure_table(client)
        ensure_historical_table(client)
    return report_store.save(client, tables, day, prices, history_rows(report),
                             previous_history_keys, preview=preview, expected=expected)


def inspect_report(report):
    return write_report(get_bq_client(), report, preview=True)


def normalize_report_date(date_str: str) -> str:
    if not date_str:
        return date_str
    for fmt in ('%d.%m.%Y', '%d-%m-%Y', '%Y-%m-%d', '%m.%d.%Y'):
        try:
            return datetime.strptime(date_str, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return date_str


def fetch_latest_prices(client: bigquery.Client) -> dict:
    query = f"""
        WITH report_rows AS (
          SELECT report_date, market, state, arrivals, category, variety, min_price,
                 max_price, mid_price, note, market_status, summary_text, ingested_at
          FROM `{PROJECT_ID}.{DATASET_ID}.{CHILLI_PRICES_VIEW}`
          WHERE category != 'SUMMARY'
          UNION ALL
          -- The clean view drops all but one comment in a multi-line summary.
          SELECT report_date, market, state, arrivals, category, variety, min_price,
                 max_price, mid_price, note, market_status, summary_text, ingested_at
          FROM `{PROJECT_ID}.{DATASET_ID}.{TABLE_ID}`
          WHERE category = 'SUMMARY'
          QUALIFY ingested_at = MAX(ingested_at) OVER (PARTITION BY report_date, market, state)
        ), normalized AS (
          SELECT
            report_date,
            market,
            state,
            arrivals,
            category,
            variety,
            min_price,
            max_price,
            mid_price,
            note,
            market_status,
            summary_text, ingested_at,
            CASE
              WHEN SAFE.PARSE_DATE('%Y-%m-%d', report_date) IS NOT NULL THEN SAFE.PARSE_DATE('%Y-%m-%d', report_date)
              WHEN SAFE.PARSE_DATE('%d.%m.%Y', report_date) IS NOT NULL THEN SAFE.PARSE_DATE('%d.%m.%Y', report_date)
              WHEN SAFE.PARSE_DATE('%d-%m-%Y', report_date) IS NOT NULL THEN SAFE.PARSE_DATE('%d-%m-%Y', report_date)
              WHEN SAFE.PARSE_DATE('%m.%d.%Y', report_date) IS NOT NULL THEN SAFE.PARSE_DATE('%m.%d.%Y', report_date)
              ELSE NULL
            END AS parsed_date
          FROM report_rows
        )
        SELECT
          report_date,
          market,
          state,
          arrivals,
          category,
          variety,
          min_price,
          max_price,
          mid_price,
          note,
          market_status,
          summary_text, ingested_at
        FROM normalized
        WHERE parsed_date = (
          SELECT MAX(parsed_date) FROM normalized
        )
        ORDER BY category, variety, summary_text
    """
    results = client.query(query).result()
    rows = [dict(row.items()) for row in results]

    if not rows:
      return {
        'report_date': '', 'market': 'Guntur', 'state': 'Andhra Pradesh',
        'arrivals': {}, 'prices': [], 'summary': [], 'market_status': ''
      }

    # A corrected full image replaces stale same-day labels from older batches.
    batches = [r['ingested_at'] for r in rows if r.get('summary_text') == 'verified-image-v1']
    if batches:
        newest_image = max(batches)
        rows = [r for r in rows if r['ingested_at'] >= newest_image]
    first = rows[0]
    report = {
      'report_date': first.get('report_date', ''),
      'market': first.get('market', 'Guntur'),
      'state': first.get('state', 'Andhra Pradesh'),
      'arrivals': {},
      'prices': [],
      'summary': [],
      'market_status': first.get('market_status', ''),
    }

    for row in rows:
      if row.get('category') == 'COMMENTARY':
        report['commentary'] = market_insights.commentary(row.get('summary_text'))
        continue
      if row.get('category') == 'SUMMARY':
        text = row.get('summary_text', '')
        if text:
          report['summary'].extend(text.splitlines())
        continue

      arrivals_raw = row.get('arrivals') or '{}'
      if isinstance(arrivals_raw, str):
        try:
          report['arrivals'] = ast.literal_eval(arrivals_raw)
        except Exception:
          report['arrivals'] = {}

      if row.get('category') in ('AC', 'NON AC', 'NEW') and row.get('variety'):
        report['prices'].append({
          'category': row.get('category', ''),
          'variety': row.get('variety', ''),
          'min': row.get('min_price') or 0,
          'max': row.get('max_price') or 0,
          'mid': row.get('mid_price'),
          'note': row.get('note'),
        })

    return report

# ─── FastAPI app ──────────────────────────────────────────────────────────────

from starlette.middleware.base import BaseHTTPMiddleware

class ExplicitCORSMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "POST, GET, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        return response


app = FastAPI(title="Devika Exim Market API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(ExplicitCORSMiddleware)


class PriceItem(BaseModel):
    category: str
    variety: str
    min: Optional[int] = None
    max: Optional[int] = None
    mid: Optional[int] = None
    note: Optional[str] = None


class ParsedReport(BaseModel):
    report_date: str
    market: str = 'Guntur'
    state: str = 'Andhra Pradesh'
    arrivals: Dict[str, Any] = Field(default_factory=dict)
    prices: List[PriceItem] = Field(default_factory=list)
    summary: List[str] = Field(default_factory=list)
    market_status: str = ''


class ReportRequest(BaseModel):
    raw_text: str
    replace_version: Optional[str] = None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/")
def root():
    return {"status": "ok", "service": "devikaexim-market-api", "health": "/health"}


admin_bearer = HTTPBearer(auto_error=False)


def admin_settings():
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    emails = {
        email.strip().lower()
        for email in os.getenv("ADMIN_EMAILS", "").split(",")
        if email.strip()
    }
    if not client_id or not emails:
        raise HTTPException(503, "Admin sign-in is not configured.")
    return client_id, emails


@app.get("/api/admin/config")
def admin_config(response: Response):
    response.headers["Cache-Control"] = "no-store"
    client_id, _ = admin_settings()
    return {"client_id": client_id}


def require_admin(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(admin_bearer),
):
    client_id, emails = admin_settings()
    unauthorized = HTTPException(
        401, "Please sign in with Google again.", headers={"WWW-Authenticate": "Bearer"}
    )
    if not credentials:
        raise unauthorized
    try:
        # Verify Google's signature, audience, issuer and token lifetime before
        # accessing any identity fields. Never trust email supplied by the UI.
        transport = GoogleRequest()
        try:
            claims = id_token.verify_oauth2_token(
                credentials.credentials, transport, audience=client_id
            )
        finally:
            transport.session.close()
    except google_errors.TransportError:
        raise HTTPException(503, "Google verification unavailable. Try again later.") from None
    except (ValueError, google_errors.GoogleAuthError, TypeError, KeyError):
        raise unauthorized from None

    email = str(claims.get("email", "")).lower()
    if not claims.get("sub") or not isinstance(claims.get("exp"), int) or claims["exp"] <= time.time():
        raise unauthorized
    # Google is authoritative for Gmail and verified Workspace identities.
    if (claims.get("email_verified") is not True or email not in emails
            or not (email.endswith("@gmail.com") or claims.get("hd"))):
        raise HTTPException(403, "This Google account does not have admin access.")
    return {"email": email, "expires_at": claims["exp"]}


@app.get("/api/admin/me")
def admin_identity(response: Response, admin: dict = Depends(require_admin)):
    response.headers["Cache-Control"] = "no-store"
    return admin


@app.post("/api/reports", dependencies=[Depends(require_admin)])
def ingest_report(request: ReportRequest):
    if not request.raw_text.strip():
        raise HTTPException(status_code=400, detail="raw_text is required")

    try:
        report = parse_market_report(request.raw_text)
        if not report['report_date']:
            raise HTTPException(status_code=400, detail="Could not parse report date")
        return publish_report(report, expected=request.replace_version)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class ParseRequest(BaseModel):
    raw_text: str


class ParsedReport(BaseModel):
    report_date: str
    market: str = 'Guntur'
    state: str = 'Andhra Pradesh'
    arrivals: Dict[str, Any] = Field(default_factory=dict)
    prices: List[PriceItem] = Field(default_factory=list)
    summary: List[str] = Field(default_factory=list)
    market_status: str = ''


@app.post("/api/reports/parse", dependencies=[Depends(require_admin)])
def parse_report_with_llm(request: ParseRequest):
    return extract_text_report(request.raw_text)


def with_comparisons(report, client=None):
    # A lookup outage must not prevent access to the original price report.
    report.pop("comparison", None)
    if not report.get("prices"):
        return report
    try:
        day = datetime.strptime(normalize_report_date(report["report_date"]), "%Y-%m-%d").date()
        return market_insights.enrich(client or get_bq_client(),
                                      f"{PROJECT_ID}.{DATASET_ID}.{TABLE_ID}", report, day)
    except Exception as exc:
        print("Market comparison unavailable:", type(exc).__name__)
        return report


def extract_text_report(raw_text: str):
    if not OPENAI_API_KEY or not OpenAI:
        raise HTTPException(status_code=500, detail="LLM parsing not configured")

    try:
        import os as _os
        for _key in ['HTTP_PROXY', 'HTTPS_PROXY', 'OPENAI_PROXY', 'ALL_PROXY', 'NO_PROXY']:
            _os.environ.pop(_key, None)
        client = OpenAI(api_key=OPENAI_API_KEY)
        
        prompt = """Parse this Guntur chilli market report and return a JSON object with this exact schema:
{
  "report_date": "DD.MM.YYYY",
  "market": "Guntur",
  "state": "Andhra Pradesh",
  "arrivals": {},
  "prices": [],
  "summary": [],
  "market_status": "",
  "commentary": ""
}

Rules:
- report_date format DD.MM.YYYY. Market Guntur, state Andhra Pradesh.
- arrivals: only include reported bag counts as strings keyed by ac, non_ac or new. Otherwise use {}.
- prices: one object per quoted grade with category, variety, min, max, unit and note.
  Copy min and max as numbers exactly as printed, without currency symbols or commas.
  Never multiply, scale or convert prices. Unit is "quintal" unless the source
  explicitly states a per kg price, in which case use "kg".
  For a single quote use that price for both endpoints.
- category: "AC", "NON AC" or "NEW". Keep new arrivals separate.
- variety: uppercase. Preserve numbers, aliases, slash names and grade qualifiers.
- note: only modifiers explicitly attached to this price line, otherwise an empty string.
- summary: only verbatim source market notes.
- market_status: only where explicitly stated, otherwise an empty string.

""" + market_insights.COMMENTARY_PROMPT + """
Raw text:
""" + raw_text

        response = client.responses.create(
            model="gpt-4o-mini",
            input=[
                {"role": "system", "content": "You are a market report parser. Return only valid JSON, no markdown, no explanations."},
                {"role": "user", "content": prompt}
            ],
            temperature=0, store=False, extra_body={"text": {"format": {"type": "json_object"}}}
        )

        content = response.output[0].content[0].text
        # Remove markdown code blocks if present
        if content.startswith("```json"):
            content = content[7:]
        if content.startswith("```"):
            content = content[3:]
        if content.endswith("```"):
            content = content[:-3]
        content = content.strip()

        parsed = json.loads(content)
        try:
            market_insights.normalize_text_prices(parsed["prices"], raw_text)
        except (ValueError, TypeError, KeyError, ArithmeticError):
            raise HTTPException(422, "Check price amounts and units against the source and retry.") from None
        parsed["commentary"] = market_insights.commentary(parsed.get("commentary"))
        return with_comparisons(parsed)

    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"LLM parse error: {str(e)}")


class ImageParseRequest(BaseModel):
    image_base64: str
    filename: str = ""


@app.post("/api/reports/parse-image", dependencies=[Depends(require_admin)])
def parse_report_image(req: ImageParseRequest):
    return extract_image_report(req.image_base64, req.filename)


def extract_image_report(image_base64: str, filename: str):
    if not OPENAI_API_KEY or not OpenAI:
        raise HTTPException(status_code=500, detail="LLM parsing not configured")

    try:
        return with_comparisons(report_image.extract(OPENAI_API_KEY, image_base64, filename))
    except (ValueError, TypeError, KeyError) as exc:
        print("Unverified report image:", type(exc).__name__)
        raise HTTPException(422, "Could not verify every row. Retry with a clearer image or paste the text.") from None
    except Exception as exc:
        print("Image extraction failed:", type(exc).__name__)
        raise HTTPException(502, "Image parser unavailable. Please retry.") from None


@app.get("/api/prices/history")
def get_price_history(variety: str = 'Teja', days: int = 90):
    cache_key = f"history:{variety}:{days}"
    cached = cache_get(cache_key, 600)
    if cached is not None:
        return cached
    try:
        client = get_bq_client()
        query = f"""
            SELECT date, variety, grade, min_price, max_price
            FROM `{PROJECT_ID}.{DATASET_ID}.historical_prices`
            WHERE variety = @variety
              AND date >= DATE_SUB(CURRENT_DATE(), INTERVAL @days DAY)
            ORDER BY date ASC, grade ASC
        """
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("variety", "STRING", variety),
                bigquery.ScalarQueryParameter("days", "INT64", days),
            ]
        )
        results = client.query(query, job_config=job_config).result()
        rows = [dict(row.items()) for row in results]
        result = {"variety": variety, "days": days, "data": rows}
        cache_set(cache_key, result)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/prices/varieties")
def get_varieties():
    cache_key = "varieties:all"
    cached = cache_get(cache_key, 86400)
    if cached is not None:
        return cached
    try:
        client = get_bq_client()
        query = f"""
            SELECT DISTINCT variety, grade
            FROM `{PROJECT_ID}.{DATASET_ID}.historical_prices`
            ORDER BY variety, grade
        """
        results = client.query(query).result()
        rows = [dict(row.items()) for row in results]
        result = {"varieties": rows}
        cache_set(cache_key, result)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/prices/trends")
def get_price_trends():
    cache_key = "trends:all"
    cached = cache_get(cache_key, 3600)
    if cached is not None:
        return cached
    try:
        client = get_bq_client()
        query = f"""
            WITH monthly AS (
              SELECT
                FORMAT_DATE('%Y-%m', date) AS month,
                variety,
                grade,
                AVG((min_price + max_price) / 2) AS avg_price
              FROM `{PROJECT_ID}.{DATASET_ID}.historical_prices`
              WHERE variety IN ('Teja', '334/Sannam', 'Byadgi', '341', 'DD', 'Armoor')
                AND grade = 'Best'
              GROUP BY month, variety, grade
            )
            SELECT month, variety, grade, avg_price
            FROM monthly
            ORDER BY month ASC, variety ASC
        """
        results = client.query(query).result()
        rows = [dict(row.items()) for row in results]
        result = {"data": rows}
        cache_set(cache_key, result)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/prices/latest")
def get_latest_prices():
    cache_key = "latest:prices"
    cached = cache_get(cache_key, 300)
    if cached is not None:
        return cached
    try:
        client = get_bq_client()
        report = with_comparisons(fetch_latest_prices(client), client)
        cache_set(cache_key, report)
        return report
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/reports/json", dependencies=[Depends(require_admin)])
def ingest_parsed_report(report: Dict[str, Any]):
    return publish_report(report, expected=report.pop("replace_version", None))


def publish_report(report: Dict[str, Any], *, expected=None):
    if not report.get('report_date', '').strip():
        raise HTTPException(status_code=400, detail="report_date is required")

    try:
        client = get_bq_client()
        result = write_report(client, report, expected=expected)
        cache_clear_prefix("latest:")
        cache_clear_prefix("trends:")
        cache_clear_prefix("history:")
        cache_clear_prefix("varieties:")
        return {
            "status": "ok",
            "action": result.get("action", "publish"),
            "report_date": report['report_date'],
            "prices_count": len(report.get('prices', [])),
            "summary_count": len(report.get('summary', [])),
            "rows_written": result['chilli_prices_count'],
            "historical_rows_written": result['historical_count'],
        }
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


# ─── Telegram report approval ──────────────────────────────────────────────────

if __package__:
    from . import telegram_reports, report_image, report_store, market_insights
else:
    import telegram_reports, report_image, report_store, market_insights


@app.post("/api/telegram/webhook", include_in_schema=False)
def telegram_webhook(request: Request, update: dict):
    return telegram_reports.handle(
        request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""),
        update, extract_text_report, extract_image_report, publish_report, inspect_report, get_latest_prices,
    )


# ─── Enquiry Models ────────────────────────────────────────────────────────────

class EnquiryCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    phone: str = Field(..., min_length=10, max_length=20)
    email: Optional[str] = Field(None, max_length=100)
    variety: Optional[str] = Field(None, max_length=50)
    grade: Optional[str] = Field(None, max_length=30)
    quantity_quintals: Optional[int] = Field(None, ge=1)
    location: Optional[str] = Field(None, max_length=100)
    message: Optional[str] = Field(None, max_length=500)
    source_page: Optional[str] = Field(None, max_length=50)  # home, contact, products, etc.


class EnquiryResponse(BaseModel):
    enquiry_id: str
    status: str
    message: str


# ─── BigQuery: Enquiries Table ────────────────────────────────────────────────

def ensure_enquiries_table(client: bigquery.Client):
    dataset_ref = client.dataset(DATASET_ID)
    table_ref = dataset_ref.table("enquiries")
    try:
        client.get_table(table_ref)
    except Exception:
        schema = [
            bigquery.SchemaField('enquiry_id', 'STRING', mode='REQUIRED'),
            bigquery.SchemaField('name', 'STRING', mode='REQUIRED'),
            bigquery.SchemaField('phone', 'STRING', mode='REQUIRED'),
            bigquery.SchemaField('email', 'STRING'),
            bigquery.SchemaField('variety', 'STRING'),
            bigquery.SchemaField('grade', 'STRING'),
            bigquery.SchemaField('quantity_quintals', 'INT64'),
            bigquery.SchemaField('location', 'STRING'),
            bigquery.SchemaField('message', 'STRING'),
            bigquery.SchemaField('source_page', 'STRING'),
            bigquery.SchemaField('status', 'STRING', mode='REQUIRED'),
            bigquery.SchemaField('created_at', 'TIMESTAMP', mode='REQUIRED'),
            bigquery.SchemaField('updated_at', 'TIMESTAMP', mode='REQUIRED'),
        ]
        table = bigquery.Table(table_ref, schema=schema)
        table.time_partitioning = bigquery.TimePartitioning(field="created_at")
        client.create_table(table)
        print("Created table enquiries")


# ─── Telegram Integration ────────────────────────────────────────────────────────

async def send_telegram_notification(enquiry: dict) -> bool:
    """Send Telegram notification for new enquiry."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    if not bot_token or not chat_id:
        print("Telegram credentials not configured, skipping notification")
        return False

    try:
        import httpx
        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"

        def field(key: str, fallback: str = "Not specified") -> str:
            value = str(enquiry.get(key) or "").strip() or fallback
            return escape(value[:200] if key == "message" else value)

        quantity = enquiry.get("quantity_quintals")
        amount = f"{quantity} quintals" if quantity else "Not specified"
        message = (
            f"🔔 <b>New Enquiry - Devika Exim</b>\n\n"
            f"<b>ID:</b> {field('enquiry_id')}\n"
            f"<b>Name:</b> {field('name')}\n"
            f"<b>Phone:</b> {field('phone')}\n"
            f"<b>Variety:</b> {field('variety')}\n"
            f"<b>Grade:</b> {field('grade')}\n"
            f"<b>Quantity:</b> {amount}\n"
            f"<b>Location:</b> {field('location')}\n"
            f"<b>Message:</b> {field('message', 'No message')}\n"
            f"<b>Source:</b> {field('source_page', 'web')}"
        )

        payload = {
            "chat_id": chat_id,
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": True
        }

        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(url, json=payload)
        if resp.is_success and resp.json().get("ok") is True:
            print(f"Telegram accepted enquiry {enquiry.get('enquiry_id')}")
            return True
        # A Telegram response can echo customer details. Never log the body or URL.
        print(f"Telegram rejected enquiry {enquiry.get('enquiry_id')} (HTTP {resp.status_code})")
        return False
    except Exception as exc:
        print(f"Telegram notification error for {enquiry.get('enquiry_id')}: {type(exc).__name__}")
        return False


# ─── Enquiry Endpoint ──────────────────────────────────────────────────────────

@app.post("/api/enquiries", response_model=EnquiryResponse)
async def create_enquiry(enquiry: EnquiryCreate):
    """Create a new enquiry from website form."""
    import uuid

    enquiry_id = f"ENQ-{uuid.uuid4().hex[:8].upper()}"
    now = datetime.utcnow().isoformat()

    try:
        client = get_bq_client()
        ensure_enquiries_table(client)

        row = {
            'enquiry_id': enquiry_id,
            'name': enquiry.name,
            'phone': enquiry.phone,
            'email': enquiry.email,
            'variety': enquiry.variety,
            'grade': enquiry.grade,
            'quantity_quintals': enquiry.quantity_quintals,
            'location': enquiry.location,
            'message': enquiry.message,
            'source_page': enquiry.source_page,
            'status': 'NEW',
            'created_at': now,
            'updated_at': now,
        }

        errors = client.insert_rows_json(f"{PROJECT_ID}.{DATASET_ID}.enquiries", [row])
        if errors:
            raise Exception(f"BigQuery insert errors: {errors}")

        # Cloud Run can suspend CPU after the response. Finish the attempt first,
        # but never ask a buyer to resubmit an enquiry already stored in BigQuery.
        try:
            await asyncio.wait_for(send_telegram_notification(row), timeout=6)
        except asyncio.TimeoutError:
            print(f"Telegram notification timed out for {enquiry_id}")

        return EnquiryResponse(
            enquiry_id=enquiry_id,
            status="success",
            message="Enquiry submitted successfully. We'll contact you soon."
        )

    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/enquiries/{enquiry_id}")
async def get_enquiry(enquiry_id: str):
    """Get enquiry by ID."""
    try:
        client = get_bq_client()
        query = f"""
            SELECT * FROM `{PROJECT_ID}.{DATASET_ID}.enquiries`
            WHERE enquiry_id = @enquiry_id
            LIMIT 1
        """
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("enquiry_id", "STRING", enquiry_id),
            ]
        )
        results = client.query(query, job_config=job_config).result()
        rows = [dict(row.items()) for row in results]

        if not rows:
            raise HTTPException(status_code=404, detail="Enquiry not found")

        return rows[0]
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
