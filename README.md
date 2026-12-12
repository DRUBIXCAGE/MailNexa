# MailNexa (Stage 1 + Stage 2)

Multi-user invoice generation, SMTP sending, and deliverability-testing tool: one superadmin, users with their own data and prepaid sending credits.

MailNexa lets you configure your own SMTP server (credentials encrypted at rest), import an order CSV with interactive column mapping and validation, generate sequential order IDs and invoice metadata, preview invoices on screen, send multipart emails with ephemeral PDF attachments through your SMTP server, and inspect genuine SMTP responses (`ACCEPTED` / `REJECTED` / `FAILED` / `BOUNCED`) plus Stage 2 deliverability signals (SPF/DKIM/DMARC + alignment, DNSBL blocklists, Gmail/Outlook/Yahoo seed inbox placement, IMAP bounce capture, and an explainable risk estimate).

> **Scope:** Single-user, local-first, no login, no multi-tenancy, no billing, no marketplace, no Celery/Redis. Clean module seams remain under `backend/app/modules/queue/` for Stage 3 (Celery/Redis queue, retries with backoff, per-domain pacing, automatic suppression on hard bounce, template editor, reconciliation).

---

## Repository Structure

```text
MailNexa/
├── .env.example              # Environment variable template
├── docker-compose.yml        # PostgreSQL + Redis + FastAPI + Celery worker/beat + Next.js frontend
├── sample_data/
│   └── sample_orders.csv     # Example CSV (includes multi-line order & invalid test rows)
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/              # Database migrations
│   ├── app/
│   │   ├── core/             # Config, SQLAlchemy engine, Fernet credential encryption
│   │   ├── models/           # settings, sequences, customers, orders, invoices, email_jobs, import_batches, deliverability tables
│   │   ├── schemas/          # Pydantic v2 request/response schemas
│   │   ├── services/         # Sequence locking, CSV import, Decimal order math, ReportLab+Pillow PDF, SMTP, batch sender
│   │   ├── api/              # FastAPI routers (incl. /api/deliverability)
│   │   └── modules/          # Stage 2 deliverability (auth, bounce, seed_inbox, blocklist, risk) & Stage 3 seams
│   └── tests/                # Pytest unit and end-to-end API tests
└── frontend/
    ├── Dockerfile
    ├── next.config.ts        # Proxies /api/* to the FastAPI backend
    └── src/
        ├── app/              # Dashboard, Orders, Import, Email History, Deliverability, SMTP Settings
        ├── components/       # Responsive navbar, status badges, native dialogs, theme toggle
        └── lib/              # Typed API client and formatters
```

---

## Quick Start (Docker Compose)

1. **Create `.env` from `.env.example`:**

   ```bash
   cp .env.example .env
   ```

2. **Generate a Fernet encryption key** and set `MAILNEXA_ENCRYPTION_KEY` in `.env`:

   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

3. **Start PostgreSQL, FastAPI backend (runs Alembic migrations automatically), and Next.js frontend:**

   ```bash
   docker compose up --build
   ```

4. **Open the app:**
   - Dashboard UI: http://localhost:3000
   - Backend API docs: http://localhost:8000/docs

5. **Test end-to-end:**
   1. Go to **SMTP Settings** (`/settings`), enter your SMTP host/port/TLS/credentials and sender details, click **Save SMTP settings**, then **Test connection**, then **Send test email to myself**.
   2. Go to **Import** (`/import`), upload `sample_data/sample_orders.csv`, review the auto-detected mapping, click **Validate & preview orders**, optionally download the 2 rejected rows, and click **Import valid orders**.
   3. Go to **Orders** (`/orders`) to preview an invoice on screen or open the rendered PDF preview.
   4. Click **Send invoices** from **Dashboard** or **Orders**, confirm the batch summary, and inspect real SMTP responses under **Email History** (`/history`).
   5. Open **Deliverability** (`/deliverability`) to run SPF/DKIM/DMARC & DNSBL checks, register Gmail/Outlook/Yahoo IMAP seed mailboxes for placement tests, and configure an IMAP bounce mailbox to capture delayed RFC 3464 DSNs.

---

## Stage 2: Deliverability & Inboxing Checks

- **Authentication (SPF, DKIM, DMARC):** Inspects DNS TXT records (`v=spf1`, `<selector>._domainkey`, `_dmarc`) and, when an active seed mailbox is registered, sends a live probe through your SMTP and reads back `Authentication-Results` over IMAP to verify real SPF/DKIM/DMARC pass and domain alignment (live results are preferred over DNS-only guesses).
- **Bounce Capture (IMAP / RFC 3464):** Outgoing invoice jobs include a unique `Message-ID` and `X-MailNexa-Job-Token` (`envelope_token`, plus optional `+token` VERP envelope sender when enabled on the bounce mailbox). Polling parses `multipart/report; report-type=delivery-status` DSNs, classifies `HARD` (`5.x.x`/`5xx`) vs `SOFT` (`4.x.x`/`4xx`) bounces, and updates matching `email_jobs` to `BOUNCED`.
- **Seed Inbox-Placement Test:** Sends an ephemeral test invoice PDF to registered Gmail, Outlook, and Yahoo seed accounts, polls `INBOX` and provider Spam/Junk folders (`[Gmail]/Spam`, `Junk`, `Bulk`), and records `Inbox` / `Spam` / `Not found`. Seed results are labeled as **indications only**, not proof for real recipients.
- **Blocklist Lookups:** Queries domain and public IPv4 DNSBLs (`zen.spamhaus.org`, `b.barracudacentral.org`, `bl.spamcop.net`, `dbl.spamhaus.org`, `multi.surbl.org`), skipping private/loopback IPs and surfacing Spamhaus open-resolver policy codes (`127.255.255.*`) as errors rather than false listings.
- **Explainable Risk Estimate (`LOW` / `MODERATE` / `HIGH` / `CRITICAL`):** Combines observable authentication, blocklist, seed-inbox, and bounce signals into an explicit estimate with exact reasons and recommended fixes—never a fabricated score and never claiming "inbox delivered" from an SMTP `250`.

---

## Stage 3: Reliability, Automation & Template Editor

- **Celery + Redis with Transactional Outbox:** Sending runs in a Celery worker (`worker`) outside the HTTP request path. PostgreSQL remains the source of truth: every state transition writes an `outbox` row inside the DB transaction, while Redis carries wake-up signals. A periodic Celery Beat task (`beat`) sweeps undispatched outbox events, expired worker leases, and stale temp PDFs.
- **Idempotency & Leases (`UNKNOWN` Safety):** Worker executions claim `(job_id, purpose)` in `job_idempotency` so replayed tasks do nothing. Before SMTP hand-off, workers record `smtp_handoff_started_at`; if a worker lease expires *after* hand-off, the job is marked `UNKNOWN` and never auto-resent without manual review.
- **Exponential Backoff Retries & Dead-Letter Queue:** Transient `4xx`/timeout failures retry with exponential backoff + jitter up to `max_attempts`; permanent `5xx` rejections fail fast and move to `dead_letters`, where they can be manually retried or cancelled under **Queue & Dead-Letter** (`/automation`).
- **Per-Domain & Connection Token-Bucket Pacing:** Postgres row-locked `rate_limits` buckets throttle bursts per recipient domain (`gmail.com`, `outlook.com`, `yahoo.com`, `default`) and per SMTP connection.
- **Automatic Suppression & Audit Log:** Hard bounces (Stage 2 DSN capture or Stage 3 permanent `550`/`551`/`553` rejections) automatically add recipients to `suppressions`. Future sends are skipped with `SUPPRESSED`, and all additions/removals are recorded in `suppression_audit_logs` (`/suppressions`).
- **Daily Reconciliation:** Celery Beat runs a daily audit (also runnable on-demand at `/reconciliation`) verifying every order has an invoice and an explained state, flagging stuck jobs, `UNKNOWN` outcomes, and unresolved dead letters.
- **Versioned Invoice Template Editor (`/templates`):**
  - Supports **HTML templates (with inline CSS)** preserved verbatim except for token substitution (`{{order_id}}`, `{{invoice_number}}`, `{{invoice_date}}`, `{{customer_name}}`, `{{grand_total}}`, etc.) and `<tr data-mailnexa-row>` repeatable line items (`{{item_name}}`, `{{item_qty}}`, `{{item_unit_price}}`, `{{item_total}}`), rendered via headless Chromium. Missing required tokens are rejected; unknown tokens produce non-blocking warnings.
  - Supports **PDF / PNG / JPG overlay templates** with drag-and-drop dynamic fields, per-field font/size/alignment/color (plus custom `.ttf` fonts), and repeatable product-row region with continuation-page overflow.
  - Includes a built-in **Default (Blank Details Canvas)** template when no custom template is active.
  - **`INVOICE_OUTPUT` (`pdf_text` vs `pdf_image`):** Configurable globally, per template version, or per send batch. `pdf_image` rasterizes every page at 200 DPI into a non-selectable image-only PDF. Every invoice records both `template_version_id` and `output_format`, while generated PDFs still follow generate-send-delete.
  - **Custom HTML Email Body:** Optionally upload or edit a custom HTML email body + subject with the same tokens, always paired with an auto-generated `text/plain` multipart fallback and an optional inline page-1 invoice image embed.
 
---

## Login & Users

Every page and API endpoint needs a login, except the health check (`/api/health`) and the unsubscribe links in sent emails (`/u/...`).

- **One superadmin**, created on first start from `.env`:
  ```
  SUPERADMIN_EMAIL=you@yourcompany.com
  SUPERADMIN_PASSWORD=a-strong-password-of-10+-chars
  ```
  It is never overwritten by later restarts; change its password under **My account**.
- The superadmin adds people under **Users**: create, disable/enable, reset password, delete. New users choose their own password at first login.
- Sessions are httpOnly cookies (`Secure` automatically when `APP_BASE_URL` is `https://`). 5 wrong passwords lock an account for 15 minutes.
- Server commands if you get locked out:
  ```
  docker compose exec backend python -m app.cli reset-superadmin-password
  docker compose exec backend python -m app.cli unlock you@yourcompany.com
  docker compose exec backend python -m app.cli list-users
  ```

### Separate data per user

- Each user has their own customers, orders, invoices, SMTP accounts, templates, billing profiles, imports and email history. Nobody sees or sends with another user's data. Order and invoice numbers count separately per user.
- Data that existed before users were added belongs to the superadmin.
- Global controls are superadmin-only: pause/resume, queue speed/retries/sending hours, Automation, Suppressions, Reconciliation, and feedback hooks. Users see the queue rules read-only.
- **View as user:** the superadmin can pick a user in the bar under the menu to see (and fix) that user's data. Changes made then are saved to that user.
- A user who already has data can't be deleted. Disable them instead.

### Prepaid sending credits

- Each email accepted by the mail server uses **1 credit**. Failed emails are free. The superadmin is unlimited.
- There is no online payment. Users message you on Telegram/WhatsApp and pay, then you add credits under **Users → Credits** (with a note such as a payment reference). Every change is in the user's history.
- Set your contacts under **Queue → Buy credits contacts**. Users see "Buy credits" buttons when they have 20 or fewer credits left.
- A send that needs more credits than the user has available is refused with a clear message. Emails already queued when credits run out wait, and go out automatically after a top-up.

## Environment Variables

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `MAILNEXA_ENCRYPTION_KEY` | **Yes** | — | URL-safe base64 32-byte Fernet key used to encrypt SMTP passwords at rest. |
| `POSTGRES_USER` | No | `mailnexa` | PostgreSQL username. |
| `POSTGRES_PASSWORD` | No | `mailnexa_dev_password` | PostgreSQL password. |
| `POSTGRES_DB` | No | `mailnexa` | PostgreSQL database name. |
| `DATABASE_URL` | No | `postgresql+psycopg://mailnexa:mailnexa_dev_password@db:5432/mailnexa` | SQLAlchemy connection string used by backend & Alembic. |
| `TEMP_INVOICE_DIR` | No | `/tmp/mailnexa_invoices` | Directory for ephemeral per-job PDFs (deleted immediately after send). |
| `INVOICE_OUTPUT` | No | `pdf_text` | Default invoice PDF output mode: `pdf_text` (selectable text) or `pdf_image` (200 DPI image-only PDF). |
| `STRICT_TEMPLATE_VALIDATION` | No | `false` | When `false` (default), missing HTML tokens or repeatable blocks produce non-blocking warnings; set `true` to reject uploads with missing tokens. |
| `TEMP_FILE_MAX_AGE_SECONDS` | No | `3600` | Sweeper age threshold (1 hour) for cleaning orphaned temp files; startup also sweeps leftovers. |
| `CORS_ORIGINS` | No | `http://localhost:3000,http://127.0.0.1:3000` | Allowed CORS origins for direct backend access. |
| `INTERNAL_API_URL` | No | `http://backend:8000` | Target URL used by Next.js `/api/*` rewrites. |

---

## Significant Architectural Choices

1. **Row-locked `sequences` table (`SELECT ... FOR UPDATE`) instead of SQL `SEQUENCE`:**
   Order IDs (`ORD-YYYY-000001`) and invoice numbers (`INV-YYYY-000001`) are scoped per `(scope, period)` and generated inside the database transaction via `INSERT ... ON CONFLICT DO NOTHING` + `SELECT ... FOR UPDATE`, ensuring gap-free sequential numbering under concurrency without DDL per year.
2. **Exact `Decimal` / `NUMERIC` monetary arithmetic:**
   All CSV parsing, line totals (`quantity * unit_price`), subtotals, taxes, discounts, shipping, and grand totals are computed server-side with `decimal.Decimal` (`ROUND_HALF_UP`) and persisted in PostgreSQL `NUMERIC(14, 2)` columns.
3. **Ephemeral generate-send-delete PDF lifecycle:**
   Invoice metadata lives in `invoices`, while PDF bytes are never stored in the database or kept on disk. During sending, each job renders a ReportLab + Pillow PDF into `<TEMP_INVOICE_DIR>/<job_id>/<invoice_number>.pdf` and deletes it inside a `finally` block as soon as SMTP reaches a terminal state. A startup and post-batch sweeper removes any stale artifacts older than 1 hour. On-screen PDF previews stream directly from memory.
4. **Idempotent batch sending with real SMTP response capture:**
   Each confirmation dialog generates a client-side `idempotency_key` stored in `send_batches` with a `UNIQUE` constraint so double clicks never dispatch duplicate batches. Sending uses Python's `smtplib` with a `data()` response tracker to capture the exact server response code and message (`250 ...`, `550 ...`, etc.).
5. **Same-origin Next.js `/api/*` rewrite proxy:**
   Browser requests hit `/api/*` on the Next.js server, which forwards to FastAPI (`INTERNAL_API_URL`), avoiding CORS issues and allowing mobile testing across a local network without hardcoding backend hostnames in client code.
6. **CSV grouping rule for blank references:**
   Rows with a non-empty `source_order_reference` are grouped by `(normalized_email, source_order_reference)`. Rows with an empty `source_order_reference` are treated as individual orders so separate unreferenced purchases for the same email are not merged accidentally.
7. **Order management controls, invoice versioning, and audit trail:**
   - **Pending-only edits (`PENDING` state):** Contact fixes (`PATCH /api/orders/{id}/contact`) validate email syntax and update contact fields while keeping the exact same `order_number`, `invoice_number`, and `invoice.version`. Line-item or amount changes (`PATCH /api/orders/{id}/amounts`) recalculate totals server-side with `Decimal` and increment `invoice.version`.
   - **Post-send immutability & new invoice versions:** Sent/Terminal orders lock inline editing and cancellation; users explicitly issue a new version (`POST /api/orders/{id}/new-invoice-version`) which increments `invoice.version` and resets `send_status` to `PENDING`.
   - **Non-destructive cancellation:** Cancelling a `PENDING` order (`POST /api/orders/{id}/cancel` with a required reason) preserves the order and invoice records, excludes them from `Ready to send` and batch sends, never reuses sequential IDs, and reports them as `CANCELLED` in Dashboard/Reconciliation. Every contact edit, amount revision, cancellation, and version bump is logged in `order_audit_logs`.
   - **Selective batch sending:** The Orders screen checks all `PENDING` orders by default with a `Select all / none` toggle, passes only selected `PENDING` IDs to `/api/emails/send-batch`, and lists exact recipients in the confirmation dialog.
8. **Active template re-rendering & strict renderer health checks:**
   - Both on-screen previews and background batch sends share `resolve_render_target`, defaulting `use_active_template` to `ON` so older orders automatically regenerate from saved order data using the currently active template and `INVOICE_OUTPUT` (`pdf_text` or 200 DPI `pdf_image`) while keeping the same Order ID and Invoice number.
   - Each send records `template_version_id`, `template_label`, and `output_format` actually used on both `invoices` and `email_jobs` (visible in Email History) and writes `INVOICE_RENDERED_FOR_SEND` to `order_audit_logs`.
   - `backend/Dockerfile` configures `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`, system fonts, and Chromium `--disable-dev-shm-usage`. Startup runs an HTML->PDF + `pdf_image` probe exposed via `GET /api/health`, `POST /api/health/renderer`, and Dashboard. Rendering errors raise `TemplateRenderError` and fail jobs immediately with real error details rather than falling back silently to a blank/old format.
9. **Multi-SMTP accounts, provider presets, strict domain binding, and ops tools:**
   - **Provider presets & multi-account CRUD:** Supports Custom SMTP, Gmail (App Password), Google Workspace Relay, Amazon SES (with region builder), SendGrid, Mailgun, Postmark, Brevo, SMTP2GO, Mailjet, and Other via `/api/smtp-accounts` (`backend/app/modules/providers/` cleanly isolates SMTP transport for future HTTP API adapters). Passwords are encrypted at rest with Fernet, masked as `••••••`, never returned, and bulk-importable from CSV with downloadable rejected rows.
   - **Store-to-SMTP binding & hard caps:** Customer CSV batches bind to a chosen SMTP account (`smtp_accounts.sender_domain` alignment enforced on send — batches never cross domains or rotate accounts to bypass limits). Each account enforces configurable hard `per_minute_limit` and `daily_limit` caps under row lock (`COOLING`), pauses automatically on auth/policy errors (`PAUSED`), and lets unaffected store accounts continue sending concurrently.
   - **Bulk cancel, filters, resend, CSV exports & system health:** `/orders` and `/history` support combined filtering, CSV exports respecting active filters, `"Cancel selected"` bulk cancel on pending orders, `"Resend"` from history (reusing the same Order ID, Invoice number, and assigned SMTP; blocked for cancelled orders), and live **API / Worker / Redis / PDF Renderer** status cards on Dashboard.
10. **Batch-bound invoice template & output-format selection on Import:**
   - **Per-batch binding:** On `/import`, next to **Sending SMTP Account**, choose **Invoice Template** (defaulting to the currently active template, or **Blank Details Canvas**) and **Output format** (`Inherit template default`, `pdf_text`, or `pdf_image`). Selections are persisted on `import_batches` (`template_version_id`, `output_format`, `template_pinned`).
   - **Order inheritance & per-order override:** Committed orders inherit their batch's bound template and output format across `GET /api/orders`, `POST /api/orders/{id}/regenerate-preview`, `GET /api/orders/{id}/invoice-preview.pdf`, and batch/history sends even if the global active template changes later. An individual order can still opt in via its **"Use active template"** toggle (`PATCH /api/orders/{id}/render-preference`), and `PATCH /api/imports/{id}/template` updates a pending batch and its still-`PENDING` orders with audit logging. Every `Invoice` and `EmailJob` records the exact `template_version_id` and `output_format` used.
11. **Lenient template validation, render defaults & placeholder stripping:**
   - **Non-blocking warnings by default:** With `STRICT_TEMPLATE_VALIDATION=false` (default), HTML template uploads missing standard tokens (`{{order_id}}`/`{{order_number}}`, `{{invoice_number}}`, `{{customer_name}}`, `{{grand_total}}`) or `<tr data-mailnexa-row>` save cleanly and return non-blocking `warnings[]` (displayed in yellow in `/templates`). Only corrupt/non-UTF-8/unsupported files fail upload. Set `STRICT_TEMPLATE_VALIDATION=true` to restore hard `400` enforcement.
   - **`TOKEN_DEFAULTS` & stripping:** At render time (`html_engine.py` + `renderer.py`), missing/`None`/empty values fall back to safe defaults (`0.00` in order currency/`USD`, `"Customer"` for `customer_name`, invoice number for `order_id`/`order_number`, today's date for `invoice_date`, `"Item"`/`1` for line items, `""` for optional strings). If `<tr data-mailnexa-row>` is absent, rendering proceeds without a line-item loop; if present with no items, a single default row is rendered. Any remaining unresolved `{{...}}` placeholders are stripped before PDF generation so raw braces never appear in text or image PDFs.
   - **Lenient CSV imports:** Only `customer_email` and at least one line item (`product_name` / `item_description` / `item_name`) are required per row; omitted optional columns (`customer_name`, `quantity`, `unit_price`, `tax`, `discount`, `shipping`, `currency`, `order_date`, etc.) default cleanly instead of failing validation.
12. **USA Billing Format, Editable Billing Profiles & SMTP Connection:**
   - **US Billing Profiles (`/settings` & `/api/billing-profiles`):** Create, edit, and delete multiple US-formatted billing profiles (company legal name, billing email, phone, US street/city/state/ZIP address, Federal EIN / Tax ID, accepted payment methods, US bank name, ABA routing number, account number, optional SWIFT/BIC, payment URL / Zelle ID, remittance instructions, and default tax label).
   - **Connect Billing Profiles to SMTP Accounts:** Connect any Billing Profile to one or more SMTP accounts (`smtp_accounts.billing_profile_id` editable from either the Billing Profile card or the SMTP Account form). Orders sent through an SMTP account automatically render using its connected US Billing Profile, and individual `PENDING` orders can also edit customer/order billing fields (`PO number`, `Payment terms`, `Due date`, `Tax ID / EIN`, `Tax label`, `Billing Profile` override) in the Order Management modal.
   - **US CSV & Template Tokens + Compatibility:** Supports `{{business_tax_id}}` / `{{business_ein}}`, `{{business_phone}}`, `{{business_address}}`, `{{routing_number}}` / `{{bank_routing_number}}`, `{{swift_code}}`, `{{payment_link}}` / `{{zelle_id}}`, `{{customer_tax_id}}`, `{{state_of_supply}}`, and `{{item_sku}}` / `{{item_code}}` alongside backward-compatible aliases (`item_description`, `item_quantity`, `item_amount`, `amount_in_words`, etc.).
   - **Optional element collapse (`data-mailnexa-optional`):** Any HTML element carrying `data-mailnexa-optional` whose `{{tokens}}` all resolve empty is automatically removed before PDF generation so empty labels do not leave dangling labels.
   - **Visible mutation & connectivity toasts:** All template, order, import, settings, and send mutations display fixed red/green toasts in the viewport, turning unreachable-backend errors (`ERR_CONNECTION_REFUSED` / 502) into `"Couldn't reach the server — is the backend running?"`.
13. **Multi-Client Concurrency Engine & Deliverability Tier 0 / Tier 1:**
   - **Same-domain / client sending pools & work-conserving dispatch:** Orders and SMTP accounts carry `client_key` and `sending_domain`. At send time, the worker picks an available account strictly inside the job's `(client_key, sending_domain)` pool (LRU/round-robin; cross-domain routing is strictly forbidden). Atomic Redis token buckets (`rl:{account_id}:min:{epoch}` + `rl:{account_id}:day:{date}`) and per-account pacing (`pace:{account_id}` `SET NX PX {PACE_MS}`) enforce caps without blocking other clients: when one pool saturates, the job's `Outbox` row is reverted to `pending` (`dispatched_at = NULL`, `available_at = earliest_reset`) without burning attempt counts, letting workers dispatch unaffected clients immediately.
   - **Per-account circuit breaker & render semaphore:** Repeated SMTP failures trip `cb:{account_id}` (`CB_FAILURE_THRESHOLD`, default 5) with exponential capped backoff (`cooldown_until`), automatically resetting on success. Heavy Chromium 200-DPI PDF renders are gated by a global Redis semaphore (`RENDER_CONCURRENCY`, default 2) to prevent OOM across parallel workers.
   - **Scaling worker replicas:** Worker runs with `-c ${WORKER_CONCURRENCY:-8}` and no fixed `container_name`. Scale out safely with:
     `docker compose up -d --scale worker=3`
   - **Deliverability Tier 0 + Tier 1:**
     - **Auth Gate (`AUTH_GATE_ENABLED=true`):** Blocks dispatch per domain if current SPF, DKIM, and DMARC checks in `auth_results` are missing or failing (with an optional override checkbox when `AUTH_GATE_ALLOW_OVERRIDE=true` and an hourly Celery Beat refresh task).
     - **RFC 8058 One-Click Unsubscribe:** Every email carries `List-Unsubscribe` and `List-Unsubscribe-Post: List-Unsubscribe=One-Click`, backed by unauthenticated `GET/POST /u/{token}` auto-suppressing the recipient.
     - **Hard Bounce & FBL/ARF Auto-Suppression:** Permanent `5.x.x` bounces (`hard_bounce`) and ARF / Google Postmaster / Microsoft SNDS hooks (`POST /api/deliverability/hooks/arf`, `POST /api/deliverability/hooks/fbl-signals`) record `complaint` suppressions.
     - **Pre-send & Import Hygiene + Mandatory TLS:** Validates RFC syntax, DNS MX records (`EMAIL_CHECK_MX=true`), and disposable/role blocklists (`INVALID` job state if failed) and enforces STARTTLS/SSL (`SMTP_REQUIRE_TLS=true`).
   - **Bulk SMTP CSV Upload with Business Details & TFN:** Upload SendGrid/SMTP CSVs with optional `max_limit`/`per_day_limit`, `per_minute_limit`, `client_key`, `tfn` (Toll-Free Number), and optional business fields (`business_name`, `business_email`, `business_address`, `business_ein`, `bank_name`, `bank_account`, `bank_routing`, `payment_url`, `payment_instructions`) — automatically creating/linking an editable US Billing Profile (omitted values default cleanly to empty strings).

---

## Local Development & Tests (Without Docker)

### Backend Tests

```bash
cd backend
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest -v
```

### Frontend Build

```bash
cd frontend
npm install
npm run build
```
