# Bank statements → Excel (+ AI review)

Pull transactions from Hang Seng HK, Revolut and HSBC UK into one normalized
SQLite store, then write a formatted Excel workbook with categories, recurring
charges, anomaly flags and a written statement review.

**CSV-first.** Export transactions from each bank, drop the files in `data/`,
and the importer auto-detects HSBC UK, Revolut and Hang Seng HK formats. It
normalizes dates, amounts, debit/credit columns and currencies, stores them in
SQLite, then writes a formatted Excel workbook. A **free local AI** (OpenCode
Iceman) categorizes leftovers and writes the statement review; rule-based
analysis works with AI off.

| Bank | Typical CSV shape | Preset |
|---|---|---|
| HSBC UK | `Date, Transaction Description, Debit, Credit, Balance, Currency` | `hsbc` |
| Revolut | `Date, Description, Amount, Currency, Balance` | `revolut` |
| Hang Seng HK | `Date, Description, Amount, Balance` | `hangseng` |

The API adapters (Enable Banking, Hang Seng Open Banking, TrueLayer, Plaid)
remain in the project as optional extras — see "API routes" below for why they
are not the default.

> **Currency note:** HKD and GBP totals are never added together. Every roll-up
> is grouped by currency. There is no FX conversion.

## Quick start

```bash
cd spending-tracker
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python -m spending_tracker.cli run     # import configured CSVs -> analyze -> Excel
```

No sample or demo data is bundled. Put your own exported CSVs in `data/`
(`hangseng.csv`, `hsbc_uk.csv`, `revolut.csv` by default, or update the paths in
`config.yaml`). `run` then produces `output/spending_report.xlsx`; with no CSVs
present it reports that there are no transactions yet.

### Import any CSV ad hoc

```bash
python -m spending_tracker.cli import-csv \
    --path data/my_hsbc_export.csv --account "HSBC UK" --bank hsbc --currency GBP
```

`--bank` can be `hsbc`, `revolut`, `hangseng` or `auto` (default: detects from
headers and filename). It imports, deduplicates, and rebuilds the workbook.

### Free AI review (no API key)

`config.yaml` uses the local OpenCode CLI with the free Iceman model:

```yaml
ai:
  enabled: true
  provider: opencode
  model: opencode-go/iceman-contributor-free
  cli_path: opencode
```

Set `enabled: false` for the deterministic rule-based review instead. You can
also switch `provider: openai` with `OPENAI_API_KEY` if you prefer.

Other commands:

```bash
python -m spending_tracker.cli fetch                 # only import configured CSVs
python -m spending_tracker.cli export                # only rebuild the workbook
python -m spending_tracker.cli export --since 2026-10-01
python -m spending_tracker.cli stats                 # row count
pytest -q                                            # run tests
```

## Web dashboard (Cloudflare Workers)

Live at **https://spending-dashboard.hheylau.workers.dev** — currently showing the imported real transactions. The URL is public and unauthenticated; don't share it.

It serves:
- KPI cards, per-currency monthly and category charts
- filterable transaction table (account / currency / category / search)
- recurring charges and anomaly tables
- the AI/rule-based statement review
- **XLSX preview** with a tab per workbook sheet, plus XLSX and CSV download buttons

The Worker is self-contained: the generated report data is embedded as a text
module, so no D1/KV/R2 binding is needed at runtime. To refresh it locally:

```bash
python -m spending_tracker.cli run                 # rebuild SQLite + Excel
.venv/bin/python scripts/build_payload.py          # JSON from SQLite + workbook
.venv/bin/python scripts/build_worker.py           # copy payload into worker/src/
.venv/bin/python scripts/build_single_worker.py    # single self-contained module
cd worker && npx wrangler deploy                   # redeploy (needs Wrangler auth)
```

The deployed Worker was uploaded through the Cloudflare API; the scripts above
keep the same source of truth for future updates.

## Bank export notes

### HSBC UK — real-time CSV (best source)
Dashboard → click the account → **Posted transactions → Download → Spreadsheet (CSV) → Continue**.
The export is headerless (`date,description,signed amount`) and contains the latest
posted transactions with full merchant descriptions. Search/filter controls what
it exports; a 12-month date range works. The importer auto-detects this
headerless format. Files live in `data/hsbc/dashboard/` and
`data/hsbc/realtime_csv/`.

**Midata is not useful for current spending**: it covers only "the last 12
months ending 30 days ago" and most descriptions are redacted with `****`.
Statements under My Documents / Customer Statements are PDF-only.

### Hang Seng HK
e-Statement (banking, cards, investment) is **PDF-only** — no CSV. Downloaded
PDFs are in `data/hangseng/{banking,cards,investment}/`; parsed transaction CSVs
are in `data/hangseng_parsed/`. The web current-account transaction view has
date filters but no export control, so PDF parsing is the practical route.

## API routes (optional, not needed for CSV)

There is no free personal API key for UK transactions: Revolut's own API is
business-only, its Open Banking API requires a licensed TPP with OBIE/eIDAS
certificates, and TrueLayer explicitly refuses production access for personal
projects. Enable Banking has free restricted mode but its self-link form has no
UK country, and Revolut rejected consent on residency grounds. Hang Seng's
official API is free but needs TSP onboarding and HK Post certificates. CSV is
therefore the default. The sections below remain for when that changes.

### 1. Enable Banking - free UK/EEA Open Banking (recommended for HSBC UK + Revolut)

1. Sign in at <https://enablebanking.com/sign-in/> and register a **Production**
   application. Save the private key; redirect URL must be a real URL you control.
2. In the Control Panel, click **Activate by linking accounts** and link each
   bank account. The app becomes Active in *Account Information Restricted*
   mode - this is the free tier for your own accounts.
3. Set in `.env`:
   ```
   ENABLEBANKING_APP_ID=...
   ENABLEBANKING_PRIVATE_KEY=/absolute/path/to/private.key
   ENABLEBANKING_REDIRECT_URL=https://your-site.example/callback
   ```
4. Check your bank's exact ASPSP name and authorise once:
   ```bash
   python -m spending_tracker.cli auth --provider enablebanking --country GB --list-banks
   python -m spending_tracker.cli auth --provider enablebanking \
       --aspsp "HSBC UK" --country GB --label "HSBC UK"
   ```
   Open the printed URL, approve at your bank, then paste the callback URL.
   Session details are saved to `data/enablebanking_sessions.json`.
5. In `config.yaml`, replace that account's CSV block with:
   ```yaml
   - name: HSBC UK
     adapter: enablebanking
     currency: GBP
     settings:
       session: HSBC UK
       lookback_days: 730
   ```
6. Run `python -m spending_tracker.cli run`. Re-run the auth command when the
   ~90-day consent expires.

Consent is read-only. Enable Banking does not sell your data, but you are giving
a third party read access - revoke it in the Control Panel if you stop using it.

### 2. CSV exports (works for all three today)

Download transaction history as CSV and drop the files in `data/`. Then set
each account's settings in `config.yaml`:

```yaml
- name: Revolut
  adapter: csv
  currency: GBP
  settings:
    path: data/revolut.csv
    date_column: Date
    description_column: Description
    amount_column: Amount
    currency_column: Currency        # optional
    spend_is_negative: true          # false if your export shows spending as positive
    dayfirst: true                   # dd/mm/yyyy (HK/UK); set false for mm/dd/yyyy
    skip_rows: 0                     # header lines to ignore
```

`spend_is_negative` is the important one: most exports show spending as a
negative number, which the adapter flips to the internal convention
(**positive = money out**). If your totals come out negative, flip this flag.

Column names vary by bank. Run with the wrong name and the error message lists
the columns actually found in the file.

### 3. TrueLayer (HSBC UK, Revolut - commercial)

1. Create an app at <https://console.truelayer.com>, enable `accounts` and
   `transactions`.
2. Complete the consent flow once for each bank connection (sandbox works with
   client credentials alone).
3. Copy `.env.example` to `.env` and fill in `TRUELAYER_CLIENT_ID` and
   `TRUELAYER_CLIENT_SECRET`.
4. Replace the CSV account block with:

```yaml
- name: HSBC UK
  adapter: truelayer
  currency: GBP
  settings:
    account_id_env: HSBC_TL_ACCOUNT_ID   # optional; omit to read all linked accounts
```

### 4. Plaid (HSBC UK, Revolut where supported - free sandbox only)

1. Create a Plaid developer account and run Plaid Link once to obtain an
   `access_token` for each account.
2. `pip install plaid-python`, then set `PLAID_CLIENT_ID`, `PLAID_SECRET`,
   `PLAID_ACCESS_TOKEN` and `PLAID_ENV` in `.env`.
3. Swap the account block to `adapter: plaid` with `lookback_days: 730`.

### 5. Hang Seng HK - free official API vs CSV

Good news: Hang Seng's developer FAQ explicitly says its APIs are **currently
free of charge**, and the catalogue includes
**Account Information – Personal** for HK accounts (balances and transaction
details). HKMA lists Hang Seng's Phase III retail transaction-detail API as
launched. HSBC HK has an equivalent "Account Information – HK Personal" API.

The catch is onboarding, not price:

- Register at <https://develop.hangseng.com>, use the free sandbox to generate
  test certificates and build against mock data.
- Production access is not self-serve in the portal - it is initiated by
  calling their registration APIs directly, as a third-party service provider,
  using TLS 1.2 client certificates (X.509) and a consent journey.
- This is a developer/TSP integration, not a personal access token. There is no
  simple "get my transactions" key for an individual customer.

So the practical choice is:

- **CSV export** - fastest, no credential sharing, works today.
- **Hang Seng Open Banking API** - genuinely free and official, but a real
  integration project. A discovery-driven adapter is included and works in both
  sandbox and production; only the base URLs and certificates change.

#### Using the included Hang Seng adapter (for your own account)

The adapter is `adapter: hangseng`. It signs with PS256, uses the transport
certificate for mTLS, sends the detached `x-jws-signature`, refreshes the
5-minute access token from the 365-day refresh token, and follows the API's
pagination URLs. It has no multi-user/app-store code - it's for one account.

**Sandbox (free test certificates, no HK Post application):**
1. Register at <https://develop.hangseng.com> and activate your email.
2. Dev Hub → **Create Project**: name it, upload a CSR, download the issued
   Transport + Signing certificates, fill the software statement (role `AISP`,
   redirect URL `http://localhost:8765/callback`), choose `private_key_jwt`.
   Note the **Client ID** and **KID**.
3. Fill in `.env` using the local key/cert paths (see `.env.example`), with
   `HANGSENG_ENV=sandbox`. Sandbox test profile: `customer12` / `123456`.
4. Add the account to `config.yaml` (uncomment the `hangseng` example) and run:
   ```bash
   python -m spending_tracker.cli auth --provider hangseng --label "Hang Seng HK"
   ```
   Open the printed URL, approve the consent, paste the redirect URL back.
   Tokens are saved to `data/hangseng_tokens.json`.
5. `python -m spending_tracker.cli run`

**Production (real data for your own account):**
1. Apply to HK Post for an **Organisational** e-Cert (mTLS) and an
   **Encipherment** e-Cert (signing) - two separate CSRs.
2. Host a public JWKS endpoint with the encipherment public key.
3. Portal **Help → Contact Us → "Open Banking APIs - Personal"**; they email
   the SSA. Complete DCR against `https://api.ob.hangseng.com`.
4. Set `HANGSENG_ENV=production`, use the production Client ID/KID/certs and a
   reachable redirect URI. Consent in production is app-to-app via the Hang
   Seng Mobile App.
5. Re-run the `auth` command, then `run`.

A ready-made consent body is at `examples/hangseng_consent.json`; pass it with
`--consent-file` if you need to change permissions.

If any Hang Seng response shape differs from your sandbox, adjust
`HangSengAdapter._convert` - the mapping is intentionally small.

## AI statement review

The rule-based categorizer, recurring detection and anomaly checks all work
with **no API key**. The LLM layer is optional and adds two things:

- categorizing transactions that the rules could not label
- a short written review of the statement

Enable it:

```bash
cp .env.example .env
# set OPENAI_API_KEY=...
```

```yaml
ai:
  enabled: true
  base_url: https://api.openai.com/v1   # any OpenAI-compatible endpoint
  model: gpt-4o-mini
```

Works with OpenAI-compatible endpoints including Groq, Together and a local
Ollama server (`base_url: http://localhost:11434/v1`, any non-empty key). If the
AI call fails, the pipeline still exports the workbook using the deterministic
summary.

## What is in the workbook

| Sheet | Contents |
|---|---|
| Transactions | Every transaction, account, category, spend/income flag, stable ID |
| Monthly | Per month **and currency** totals plus category columns, bar chart |
| Categories | Category totals and averages, pie chart |
| Recurring | Suspected subscriptions/bills with cadence and first/last seen |
| Anomalies | Large-for-category charges, duplicates, suspicious round amounts |
| Review | The rule-based or AI-written statement summary |

Re-running is safe: transactions are deduplicated by a hash of date + account +
description + amount + currency.

## Moving to Google Colab

The core is plain Python, so it ports directly. Copy the project folder to
Google Drive as `MyDrive/spending-tracker`, then open
`notebooks/colab_spending_tracker.ipynb`. It mounts Drive, installs the
requirements, points `sys.path` at the copied folder and runs the same pipeline.
Keep `.env` out of Drive if you can — in Colab, prefer setting secrets through
the Secrets panel and `os.environ` before calling `run()`.

## Security

- Credentials live in `.env`, which is gitignored in any real repository. Don't
  paste them into `config.yaml`.
- Open Banking consent gives a third party read access to your transactions.
  Use regulated AISPs and revoke consent you no longer need.
- The SQLite database contains raw descriptions. Treat `data/` and `output/`
  as sensitive.
- AI categorization sends merchant descriptions and amounts to the configured
  endpoint. Set `ai.enabled: false` if you don't want that.

## Layout

```
spending_tracker/
  models.py        Transaction + parsers
  config.py        YAML + env loading, path resolution
  storage.py       SQLite with idempotent upserts
  categorizer.py   Regex merchant rules
  analysis.py      Recurring, anomalies, per-currency roll-ups
  ai.py            Optional OpenAI-compatible review
  exporters.py     Formatted Excel with charts
  pipeline.py      Orchestration
  cli.py           CLI
  adapters/        csv / enablebanking (free UK) / hangseng (free HK) / truelayer / plaid
```
