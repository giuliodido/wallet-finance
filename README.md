# Wallet

[![CI](https://github.com/giuliodido/wallet-finance/actions/workflows/ci.yml/badge.svg)](https://github.com/giuliodido/wallet-finance/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Household finances are spread across bank, card, PayPal and broker exports, and hosted aggregators require handing that history to a third party.
Wallet is a self-hosted app (Python, FastAPI, SQLite) that imports CSV, XLSX and text PDF statements and reconciles them on your own machine.
It binds to loopback and is meant to be reached through a private network. The interface is in Italian.

## Visual Walkthrough

All screenshots use synthetic data.

### 1. Login

![Login](docs/screenshots/01-login.png)

### 2. Dashboard with balances and charts

![Dashboard with balances and charts](docs/screenshots/02-dashboard-overview.png)

### 3. Transactions filtered by text

![Transactions filtered by text](docs/screenshots/03-transactions-filters.png)

### 4. Statement import preview, nothing saved until confirmed

![Statement import preview, nothing saved until confirmed](docs/screenshots/04-statement-import.png)

## Architecture & Data Flow

```mermaid
flowchart LR
    U["Browser"] -->|"HTTPS via Tailscale Serve"| M["Security middleware"]
    M --> R["FastAPI routes"]
    F["Statement file"] --> V["Upload validation"]
    V --> P["Parsers"]
    P --> Q["Preview"]
    Q -->|"user confirms"| L["Ledger services"]
    R --> V
    R --> L
    L --> D[("SQLite")]
```

Import is two-phase: nothing reaches the ledger until the preview is confirmed. Fingerprints make repeated imports idempotent, ambiguous rows are held for review and uploaded files are not kept. Money is stored as integer minor units.

## Security & Engineering Design

Assets: transaction history, balances, account identifiers, credentials. Assumed attackers: a device on the same private network, a malicious page in the owner's browser, a crafted statement file.

| Attack Vector / Requirement | Control Implemented | Code Reference |
|---|---|---|
| Password guessing | Argon2id, attempt limit | `app/security/passwords.py`, `app/security/ratelimit.py` |
| Session theft or reuse | Random token, hashed server side, `HttpOnly`, `SameSite=Strict`, revocation | `app/security/auth.py` |
| CSRF | Per-session token, Origin and Fetch Metadata checks | `app/security/auth.py`, `app/security/http.py` |
| DNS rebinding | Host allowlist | `app/security/http.py` |
| SQL injection | Bound parameters through SQLAlchemy | `app/routes/`, `app/services/` |
| XSS, clickjacking, MIME sniffing | Output escaping, CSP, `X-Frame-Options: DENY`, `nosniff` | `app/static/app.js`, `app/security/http.py` |
| Disguised or oversized upload | Extension, declared type and content checks, size limits | `app/security/uploads.py` |
| ZIP bomb, XML entities, macros | Expansion limits, `defusedxml`, macro rejection | `app/security/uploads.py` |
| Active PDF content | Object tree inspection, text extraction only | `app/security/uploads.py` |
| CSV formula injection | Apostrophe prefix on formula-like text | `app/security/csv_safety.py` |
| Data leaks in logs | Redaction, no exception messages, no access log | `app/security/logs.py` |
| Bulk export with a hijacked session | Password confirmation, sessions removed from backups | `app/routes/backup.py` |
| Third party disclosure | Outbound lookup off by default | `app/config.py` |

Review of the original code and residual risks: [SECURITY_AUDIT.md](SECURITY_AUDIT.md).

Local SAST and exploit tests: [PENTEST_REPORT.md](PENTEST_REPORT.md).

## Quickstart (Local Demo in 60 seconds)

Requires Python 3.11 or later.

```bash
git clone https://github.com/giuliodido/wallet-finance.git
cd wallet-finance
pip install -r requirements.txt
python -m pytest -q
python seed_demo.py
python run.py
```

The full test run takes a few minutes. Open `http://127.0.0.1:8000`. `seed_demo.py` creates fictitious data and prints a random password once. The files in `sample_statements/` can be uploaded from the import page into an empty EUR account. Backups and password reset: `python admin.py backup`, `python admin.py reset-password`.

## Deployment

The server binds to `127.0.0.1` only. For access from other devices, publish it inside a private network with Tailscale Serve, which terminates HTTPS:

```bash
export WALLET_ALLOWED_HOSTS=your-host.your-tailnet.ts.net
export WALLET_COOKIE_SECURE=1
python run.py
tailscale serve --bg 8000
```

Do not use Tailscale Funnel or router port forwarding. The private network is one layer; authentication, CSRF protection, host validation and upload checks apply regardless.

| Variable | Default | Effect |
|----------|---------|--------|
| `WALLET_DATABASE_URL` | `sqlite:///data/wallet.sqlite3` | Database location |
| `WALLET_ALLOWED_HOSTS` | loopback names only | Extra accepted `Host` values, comma separated |
| `WALLET_COOKIE_SECURE` | `0` | Set `1` behind HTTPS |
| `WALLET_ENABLE_SECURITY_QUESTIONS` | `0` | Password recovery by questions |
| `WALLET_ENABLE_WEB_LOOKUP` | `0` | Sends merchant text to third party search services |

## Known Limitations & Roadmap

1. The database and backups are not encrypted at rest. Use full disk encryption; encrypted backups are the next step.
2. One password, no second factor, no per-user authorisation. People in the app are ownership labels, not accounts.
3. Parsers run in the web process without a time or memory sandbox. A crafted file within the size limits can still consume CPU.

Chart.js is bundled under its MIT license, see `app/static/vendor/chart.LICENSE.md`.
