# Devika Exim — Project Agent Guide

## Overview

**Devika Exim** (devikaexim.in) is a static website for a Guntur-based exporter of premium dried red chillies and chilli powder. The site showcases products, displays live market prices from the Guntur Mirchi Market Yard, and enables wholesale/retail orders via a Zoho form.

**Stack:**
- **Frontend:** Astro 5 (static output), TypeScript, vanilla CSS/JS
- **Backend (API):** FastAPI (Python) on Cloud Run — parses Telegram market reports, stores in BigQuery
- **Data:** Historical & daily chilli price data (JSON + BigQuery)
- **Deployment:** GitHub Actions → Cloudflare Pages (frontend), Cloud Run (API)

---

## Repository Structure

```
devikaexim/
├── api/                    # FastAPI backend
│   ├── main.py            # API endpoints, report parser, BigQuery writers
│   ├── requirements.txt   # Python deps (fastapi, google-cloud-bigquery, openai, etc.)
│   ├── Dockerfile         # Cloud Run container
│   └── .env.example       # Env var template
├── src/
│   ├── components/        # Astro components (ProductCard, PriceTrends, MarketReport)
│   ├── layouts/
│   │   └── BaseLayout.astro
│   ├── pages/             # Routes: index, products, prices, varieties, blog, contact, about, admin-parser
│   ├── data/              # Static JSON data (market reports, products, chilli prices)
│   └── scripts/           # Build-time scripts (parse-market-report.ts)
├── public/
│   ├── assets/            # Images, CSS, JS, Bootstrap
│   ├── _redirects         # Cloudflare Pages redirects
│   ├── sitemap.xml
│   ├── robots.txt
│   └── CNAME              # devikaexim.in
├── scripts/               # Python ETL scripts (historical load to BigQuery)
├── .github/workflows/
│   └── deploy.yml         # CI/CD: build Astro → deploy to Cloudflare Pages
├── astro.config.mjs       # Astro config (static output, site URL)
├── package.json
├── tsconfig.json
└── postcss.config.cjs
```

---

## Key Features

### Frontend (Astro)
- **Static site** — `output: 'static'` in `astro.config.mjs`
- **Pages:**
  - `/` — Hero, live market report, price trends, product slider, Instagram link
  - `/products.html` — Product catalog with cards (Teja, 334, Byadgi, 341, DD, Armoor, No.5, Chilli Powder)
  - `/prices.html` — Historical price charts (Chart.js)
  - `/variety.html` — Variety detail pages
  - `/blog.html` — Blog/articles
  - `/contact.html` — Contact form (Zoho)
  - `/admin-parser.html` — Admin tool to paste/parse Telegram reports
- **Components:**
  - `MarketReport.astro` — Renders latest parsed market report
  - `PriceTrends.astro` — Chart.js line charts for price history
  - `ProductCard.astro` — Reusable product display
- **Styling:** Custom CSS (`public/assets/css/styles.css`, `overrides.css`) + Bootstrap 5 (bundled locally)
- **JS:** Vanilla modules in `public/assets/js/` (slider, chart init, parser browser bundle)

### Backend API (FastAPI)
**Endpoints:**
- `GET /health` — Health check
- `POST /api/reports` — Ingest raw Telegram report text → parse → write to BigQuery
- `POST /api/reports/parse` — LLM parse (GPT-4o-mini) for complex reports
- `POST /api/reports/parse-image` — LLM parse from image (base64)
- `POST /api/reports/json` — Ingest pre-parsed JSON report
- `GET /api/prices/latest` — Latest prices from BigQuery view
- `GET /api/prices/history?variant=Teja&days=90` — Historical price series
- `GET /api/prices/varieties` — Distinct varieties/grades
- `GET /api/prices/trends` — Monthly average trends (Teja, 334, Byadgi, 341, DD, Armoor)

**Parsing Logic (`main.py`):**
- `parse_market_report()` — Regex-based parser for structured Telegram messages
- `normalize_variety()` — Maps raw variety names to canonical (TEJA, 341, ARMOUR, 334, BYADGI, DD, etc.)
- `parse_price_range()` — Extracts min/max/mid from "18000/22000" format
- `detect_category()` — AC vs NON AC
- LLM fallback for unstructured reports/images

**BigQuery Schema:**
- `chilli_prices` — Raw parsed rows (report_date, market, category, variety, min/max/mid_price, note, market_status, summary_text)
- `chilli_prices_clean` — View with normalized dates
- `historical_prices` — Aggregated daily variety/grade/min/max for charting

---

## Development Commands

```bash
# Frontend
npm install
npm run dev        # Astro dev server (localhost:4321)
npm run build      # Static build to ./dist
npm run preview    # Preview built site

# Backend (in api/)
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --reload --port 8080
```

---

## Environment Variables

| Variable | Description |
|----------|-------------|
| `GCP_PROJECT_ID` | GCP project (default: devikaexim) |
| `BQ_DATASET` | BigQuery dataset (default: market) |
| `BQ_TABLE` | Prices table (default: chilli_prices) |
| `OPENAI_API_KEY` | For LLM parsing endpoints |
| `PUBLIC_API_URL` | Frontend: API base URL (set at build or runtime) |

---

## Deployment

**Frontend:** GitHub Actions (`.github/workflows/deploy.yml`)
- Trigger: push to `main`
- Build: `npm run build`
- Deploy: Cloudflare Pages (via `wrangler pages deploy`)

**Backend:** Cloud Run (manual or CI)
```bash
gcloud run deploy devikaexim-market-api \
  --source api/ \
  --region asia-south1 \
  --allow-unauthenticated \
  --set-env-vars GCP_PROJECT_ID=devikaexim,BQ_DATASET=market,BQ_TABLE=chilli_prices \
  --set-secrets GCP_KEY_PATH=projects/devikaexim/secrets/bq-key:latest,OPENAI_API_KEY=openai-api-key:latest
```

---

## Data Flow

1. **Telegram reports** → pasted in `/admin-parser.html` or sent to `POST /api/reports`
2. **Parser** (regex + optional LLM) → structured JSON
3. **BigQuery** → `chilli_prices` table + `historical_prices` table
4. **Frontend** fetches `/api/prices/latest`, `/api/prices/history`, `/api/prices/trends`
5. **Charts** render via Chart.js in `PriceTrends.astro`

---

## Chilli Varieties (Canonical Names)

| Variety | Description |
|---------|-------------|
| TEJA / Teja S17 | High heat, vibrant red |
| 341 | High heat, deep red |
| ARMOUR / Armoor | Medium heat, bright red |
| 334 / Sannam / S10 | Moderate heat, vibrant red |
| BYADGI / 355 Byadgi | Low heat, rich color |
| DD (Devanur Deluxe) | Medium heat |
| NO 5 | Standard variety |
| 2043, BULLET, BANGARAM, ROMI, CLASSIC, SEED, FATKI | Other grades |

---

## Notes for Agents

- **Static site** — no server-side rendering; all dynamic data fetched client-side from API
- **API is separate** — deployed independently on Cloud Run; CORS enabled for all origins
- **BigQuery costs** — queries are cached in-memory (TTL: 5min–24h depending on endpoint)
- **Images** — product images in `public/assets/images/`; optimized at build
- **Schema.org** — Product JSON-LD embedded in `index.astro` for SEO
- **Redirects** — `_redirects` maps clean URLs (e.g., `/teja.html` → `/products.html#teja`)