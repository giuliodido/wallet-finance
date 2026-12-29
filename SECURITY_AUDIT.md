# Security audit

Scope: the original flat-module version of Wallet (FastAPI, SQLAlchemy, SQLite, vanilla JavaScript), reviewed by reading the source. No external penetration test or dependency CVE scan was performed. File names in the findings refer to the original layout.

References: [OWASP Top 10](https://owasp.org/www-project-top-ten/), [File Upload](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html), [CSV Injection](https://owasp.org/www-community/attacks/CSV_Injection), [Password Storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html), [CSRF Prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html), [SQL Injection Prevention](https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html).

## Findings

| ID | Severity | Finding | Remediation |
|----|----------|---------|-------------|
| 01 | High | The server signing key was also the initial login password (`wallet_web.py`, `wallet_security.py`). Disclosure of one disclosed both, and the key was printed to the console. | Signing key removed. Sessions use random tokens; the initial password is generated once and stored only as an Argon2id hash. |
| 02 | High | Merchant identification sent cleaned fragments of bank narratives to OpenStreetMap, DuckDuckGo and Wikipedia (`wallet_webid.py`). | Disabled by default; requires `WALLET_ENABLE_WEB_LOOKUP=1`. The local alias table still works. |
| 03 | Medium | A second API (`main.py`) accepted the server key as a static header, without rate limiting, and returned parser exception text. | Removed. Its import features are covered by the web API. |
| 04 | Medium | Security questions were readable without authentication and allowed a password reset with guessable answers. | Disabled by default; requires `WALLET_ENABLE_SECURITY_QUESTIONS=1`. Offline recovery codes are the default. |
| 05 | Medium | Sessions were signed stateless cookies: logout did not revoke a copied cookie. | Server-side sessions; only the SHA-256 of the token is stored. |
| 06 | Medium | Uploads were checked by extension and a two-byte or five-byte prefix. No ZIP expansion limit, XML hardening, PDF active content check or request size limit before buffering. | `app/security/uploads.py`, `defusedxml`, request body limit in `app/security/http.py`. |
| 07 | Medium | Imported text starting with `=`, `+`, `-` or `@` was stored unchanged and could execute in a spreadsheet after being copied or exported. | Neutralised at import and on manual entry (`app/security/csv_safety.py`). |
| 08 | Medium | No `Host` validation: a loopback service was reachable through DNS rebinding. | Host allowlist (`WALLET_ALLOWED_HOSTS`). |
| 09 | Medium | `GET /api/backup` returned the whole database, password hash included, to any valid session. | `POST` with CSRF token and password confirmation; session table stripped. |
| 10 | Low | Validation errors echoed the submitted values, passwords included (FastAPI default). | Custom handler returns location and message only. |
| 11 | Low | Login limiter was not atomic and grew without bound; password re-verification endpoints had no limit. | `app/security/ratelimit.py`, applied to login, recovery and re-authentication. |
| 12 | Low | Origin was checked only on authenticated requests, so login and recovery accepted cross-origin submissions. | Origin and `Sec-Fetch-Site` checks in middleware for every unsafe method. |
| 13 | Low | Unhandled errors were discarded without a log entry; database errors would carry bound values. | Logged through a redacting formatter; `hide_parameters=True`. |
| 14 | Low | Full card numbers were masked for one Excel layout only. | Luhn-validated masking on every import. |
| 15 | Low | Unbounded integers in amount fields produced server errors. | Bounded in `app/schemas.py`. |

## Checked and found adequate in the original code

- SQL injection: none found. Every query went through SQLAlchemy with bound parameters; this is unchanged and now covered by tests.
- Cross-site scripting: no unescaped sink found in the views reviewed; a restrictive `script-src 'self'` policy was already present.
- CSRF tokens, `HttpOnly` and `SameSite=Strict` cookies, `X-Frame-Options`, `nosniff` and CSP were already in place.
- Password hashing used PBKDF2-SHA256 with 600,000 iterations, which OWASP accepts. It was replaced by Argon2id.

## Repository hygiene

Removed before publication: git history, private hosting and remote access guides (including an internal hostname), deployment and self-update scripts that executed whatever was on the main branch, personal names in documentation, UI text and tests, and test figures that described a real case.

## Residual risks

- The database is not encrypted at rest. Use full disk encryption and protect backups.
- Single password, no second factor, no per-user authorisation. People in the app are ownership labels, not accounts.
- The rate limiter lives in process memory. Behind a reverse proxy all clients share one address, so one device can lock out the others for ten minutes.
- Parsers run in the web process without a time or memory sandbox. A crafted file within the limits can still consume CPU.
- Card masking and formula neutralisation are heuristics, applied to imports and manual text, not to names of accounts or people.
- `style-src` allows `'unsafe-inline'`.
- Account numbers detected in BBVA PDFs are stored as unsalted SHA-256, which is guessable by someone holding the database.
- Dependencies use version ranges and are not locked or scanned automatically. Chart.js is vendored and must be updated by hand.
