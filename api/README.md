# Devika Exim Market API

FastAPI service that parses Telegram market reports and stores them in BigQuery.

## Local development

```bash
python -m venv .venv
source .venv/bin/activate  # or `.venv\Scripts\activate` on Windows
pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --reload --port 8080
```

## Google Cloud setup

1. Create a GCP project (or use existing)
2. Enable BigQuery API
3. Create a service account with `BigQuery Data Editor` role
4. Download the service account JSON key
5. Build and deploy to Cloud Run (see below)

## Configure Google sign-in and deploy

1. In the Google Cloud project that owns the service, open **Google Auth Platform → Branding**.
   Complete setup with the application name and support and developer contacts. Choose **External**
   for personal Gmail accounts. In **Audience**, add the administrators as test users while testing.
2. In **Clients**, create a **Web application** client dedicated to Devika Exim. Add
   `https://devikaexim.in` as an authorized JavaScript origin. Add any other actual frontend
   origins separately. Use a separate development client for `http://localhost` and
   `http://localhost:4321`. No redirect URI or client secret is needed for the popup callback.
3. In **Cloud Run → devikaexim-market-api → Edit & deploy new revision → Variables & Secrets**,
   add the following environment variables to the existing container. Preserve all current
   variables, secrets and the runtime service account. Deploy the configuration revision.

   | Name | Example value |
   | --- | --- |
   | `GOOGLE_CLIENT_ID` | `123456789-example.apps.googleusercontent.com` |
   | `ADMIN_EMAILS` | `owner@gmail.com,manager@gmail.com` |

   Use the exact primary emails returned by Google. Gmail and verified Google Workspace
   accounts are supported. The list accepts individual addresses only. Never put it in
   Astro public variables or commit real configuration files.
4. From the **repository root**, confirm the project and region and deploy the updated API.
   The configuration revision alone does not protect the old code. The existing service
   must remain reachable for public charts and enquiries. Authentication is enforced in FastAPI.

   ```powershell
   gcloud run deploy devikaexim-market-api --source ./api --project YOUR_PROJECT_ID --region asia-south1
   ```

   Send all production traffic to the protected revision. Remove any directly reachable
   old revision tags serving the unprotected routes. Confirm that `GET /api/admin/config`
   returns the public client ID only and `GET /api/admin/me` returns 401 without sign-in.
5. Publish the Astro frontend using the existing GitHub Pages workflow after confirming
   the API URL. A small interruption to admin tools is expected between deployments.
   On `/admin-parser.html`, try an approved account, a second unapproved account and sign-out.
   Test a parse before publishing an actual report. Check the public price pages while signed out.
6. To change access, update only `ADMIN_EMAILS` and route all traffic to the new Cloud Run
   revision. The next protected request checks the current list. No frontend rebuild is needed.

The static admin page is public. Its workspace starts hidden and uses a Google ID token
held in memory. Expiry, refresh or sign-out requires a fresh sign-in. Sign-out clears the
local session. It does not revoke a previously issued token. Remove the account from
the allowlist to cut off access before expiry. Missing configuration denies admin access.

All four report POST routes require `Authorization: Bearer <Google ID token>` issued for
the configured client. External scripts previously using anonymous uploads must migrate
before rollout. Do not store a personal token as an automation credential.

For local development configure the two variables in `api/.env` and set
`PUBLIC_API_URL=http://localhost:8080` in the root `.env`. Use the approved localhost
origin and actual port. Restart both servers after configuration changes.
Run offline tests from the repository root with `python -m unittest api.test_admin_auth -v`
in the API virtual environment.

## Endpoints

- `GET /health` — health check
- `POST /api/reports` — ingest a Telegram report
- `GET /api/prices/latest` — fetch latest prices

## Frontend config

After deployment, set the API URL in your Astro site:

```bash
# .env file in project root
PUBLIC_API_URL=https://devikaexim-market-api-xxx.run.app
```
## Telegram report review (optional)

The webhook stays disabled unless all settings below are present. The existing
outgoing enquiry group is independent. Never use the group ID as an admin ID.

1. Confirm the bot has no competing webhook or polling process. Verify each
   operator's numeric Telegram user ID from a private message with a unique
   challenge. Set `TELEGRAM_ADMIN_IDS` to the comma-separated verified IDs.
2. Set TELEGRAM_FIRESTORE_DATABASE to the dedicated Standard Native database
   telegram-reports in asia-south1. The runtime needs document create, read,
   query and delete access. No client credentials belong on the website.
   Set TELEGRAM_ACTIVE_FROM to the activation time in Unix seconds.
   Approval expires after 30 minutes. Subsequent authorized requests clean up
   expired drafts and day-old deduplication records in batches, without paid TTL.
   Send /test for a synthetic report with only a Discard button.
3. Store a random URL-safe webhook secret in Secret Manager. Bind it as
   `TELEGRAM_WEBHOOK_SECRET`. Reuse the existing bot and OpenAI secrets.
4. Deploy the API. Register the HTTPS endpoint `/api/telegram/webhook` through
   Telegram setWebhook with the same secret_token and only message and
   callback_query updates. Keep tokens out of command history and logs.
5. In a private bot chat, send one text report or a single image and test Discard
   first. Publish writes real BigQuery rows. Check the report date, units and
   ranges before approving. The original sender alone can decide within 30 minutes.

Each update and each decision uses a create-only Firestore document. A fresh forward creates
a separate draft even if the contents match. If the result is uncertain, inspect
both price tables before resubmitting. A crash after claiming an update can
require a fresh forward. Processing runs during the webhook request. To disable
incoming reports, remove the webhook and unset the admin IDs.

## Daily report corrections

Both report submission routes and the private bot use the same BigQuery
transaction. Repeating the same prices, notes, arrivals, status and summary
returns a duplicate result without writing. A changed report requires approval
of the version shown. The JSON API returns HTTP 409 with a replacement plan.
After explicit approval, resubmit the report with the plan's `version` as
`replace_version`. Refresh a stale preview instead of retrying blindly.

Replacement applies to a complete Guntur report for one market date. It
replaces that day's market rows and associated historical keys. History
outside those keys is preserved. Image verification uses two readings and
at most one extra reading on disagreement. Manual Re-parse starts a new check.

## Market commentary and price movements

Both AI parsers request a short market note in their existing responses.
Review the note before approving publication. If available, the note is saved as
a COMMENTARY row in chilli_prices, separate from source notes and price rows.
It does not change duplicate detection. Older reports are not backfilled.

Comparisons use the latest published batch on the nearest earlier report
date for the same market and state. Only unambiguous category, label and grade
matches qualify. The percentage uses the arithmetic midpoint of each price
range. PRICE_ALERT_PERCENT defaults to 10 and applies in both directions.
Flags appear inline during Telegram and admin review and on the published
website. They do not send standalone notifications or approve reports.
