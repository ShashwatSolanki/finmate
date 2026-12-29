# Backend

## 1. Stack

The backend uses:

- FastAPI
- SQLAlchemy
- PostgreSQL
- Pydantic / pydantic-settings
- bcrypt/Passlib
- JWT
- Sentence Transformers
- yfinance
- ReportLab
- optional PEFT/Transformers inference

## 2. Structure

```text
backend/
├── app/
│   ├── api/
│   │   └── routes/
│   ├── agents/
│   ├── db/
│   ├── invoice/
│   ├── ml/
│   ├── rag/
│   ├── security/
│   └── services/
├── scripts/
├── tests/
└── requirements.txt
```

## 3. Database models

The core models include:

### User

Account identity and password hash.

### Transaction

Financial transaction data:

- user
- amount
- currency
- category
- description
- occurred date

### Budget

Category limits and budget periods, managed through an authenticated CRUD API. Every operation scopes queries to the authenticated owner; request validation enforces positive amounts, a non-empty category, and valid date periods.

### InvestmentHolding

Portfolio positions:

- symbol
- quantity
- average cost
- currency

Used for grounded portfolio valuation.

### MemoryChunk

Retrievable text for onboarding and conversation memory.

### ChatSession / ChatMessage

Persisted conversations and individual turns.

## 4. Authentication

Relevant files:

```text
backend/app/api/routes/auth.py
backend/app/api/deps.py
backend/app/security/passwords.py
backend/app/security/jwt_tokens.py
```

Registration:

1. validate input
2. check existing email
3. hash password
4. create user and verification token
5. send verification email
6. issue JWT

Login:

1. find user
2. verify password
3. check verification status
4. issue JWT

The implementation provides dual-token authentication (short-lived access tokens + long-lived rotating refresh tokens), Google OAuth integration, email verification & password reset, account linking/unlinking, and brute-force rate limiting. Authentication attempt limits use a shared Redis store when `AUTH_RATE_LIMIT_REDIS_URL` is configured; deployment/staging should require Redis rather than falling back to per-process memory.

Verification and reset messages can be sent through SMTP (`EMAIL_PROVIDER=smtp`) or the Resend HTTPS API (`EMAIL_PROVIDER=resend`). Real environments must use real delivery with `EMAIL_MOCK_MODE=false`; Resend requires `RESEND_API_KEY` and an authorized sender address. See [Free-tier staging](free-staging.md) for the Render-compatible HTTPS setup and sender restrictions.

## 5. Main API groups

### Auth

```text
POST /api/auth/register
POST /api/auth/verify-email
POST /api/auth/resend-verification
POST /api/auth/forgot-password
POST /api/auth/reset-password
POST /api/auth/login
POST /api/auth/refresh
POST /api/auth/logout
POST /api/auth/google
POST /api/auth/link/google
POST /api/auth/unlink/google
```

### Users

```text
GET    /api/users/me
PATCH  /api/users/me
POST   /api/users/change-password
DELETE /api/users/me
POST   /api/users/onboarding
GET    /api/users/onboarding/latest
GET    /api/users/onboarding/profile
```

### Transactions

```text
POST /api/transactions
GET  /api/transactions
GET  /api/transactions/summary/monthly
POST /api/transactions/import/csv
GET  /api/transactions/export/csv
```

### Budgets

```text
POST   /api/budgets
GET    /api/budgets
GET    /api/budgets/{budget_id}
PATCH  /api/budgets/{budget_id}
DELETE /api/budgets/{budget_id}
```

Updates are partial, reject explicit `null` values for supplied fields, and revalidate that the end date is not before the start date.

### Portfolio

```text
GET    /api/portfolio/summary
POST   /api/portfolio/holdings
DELETE /api/portfolio/holdings/{symbol}
```

### Invoices

```text
POST /api/invoices/parse
POST /api/invoices/parse/csv
POST /api/invoices/pdf
POST /api/invoices/pdf/structured
```

The CSV parser accepts one invoice per upload with up to 100 items. Supplier files may use `invoice_no`, `seller`, `buyer`, `item`, `quantity`, `unit_price` and `amount`. Repeated matching subtotals, CGST, SGST, IGST and totals are counted once. Conflicting invoice fields or totals prompt a correction. FinMate exports use separate line and summary records.

### Agents

```text
GET /api/agents
```

### Chat

```text
POST /api/chat/message
POST /api/chat/jobs
GET /api/chat/jobs/{id}
GET /api/chat/jobs/{id}/events
DELETE /api/chat/jobs/{id}
PATCH /api/chat/messages/{id}/feedback?rating=up|down|clear
```

The queue runs in one API process with a single worker. Use one server worker for this configuration. Each account can have four active jobs, with one per existing conversation and 24 across the service. Completed jobs become unavailable after 15 minutes or earlier under cache pressure. Server restarts clear pending jobs. Successful turns persist in the database. Job status contains the prompt and may contain provisional text, so it is restricted to the owner. Model generation checks cancellation between tokens. The final database commit checks cancellation under a lock.

The owner-only events endpoint returns newline-delimited JSON with job ID, stage, draft and terminal state. Each update replaces the previous draft. The stream sends a heartbeat after ten seconds without changes. Response metadata includes processing time and queue delay. When draft text is produced, `first_token_ms` measures submission to first visible text, including queue delay.

### Finance workspace

```text
PUT, DELETE /api/transactions/{id}
GET, POST /api/finance/plans
PUT, DELETE /api/finance/plans/{id}
GET /api/finance/receipts
GET /api/finance/search?q=...
POST /api/finance/statement?currency=INR
```

Startup creates `financial_plans` and adds a nullable `budgets.currency` for existing installations. Legacy limits require a currency before tracking. Updating a linked expense changes its receipt metadata. Deleting the expense releases the link and retains the attachment.

The plan field `cadence` defaults to `monthly` on new and existing rows. Bills also accept `weekly`, `quarterly` and `yearly`. The server and dashboard compute the next date from the original due date.

Statement preview accepts multipart field `file` up to 12 MiB, 40 PDF pages and 2,000 recognized rows. It uses text and tables, skips ambiguous entries and returns editable CSV without writing transactions. Confirmed rows go through the existing CSV importer and its duplicate checks.

### Conversations

```text
GET    /api/conversations
POST   /api/conversations
PATCH  /api/conversations/{session_id}
DELETE /api/conversations/{session_id}
GET    /api/conversations/{session_id}/messages
POST   /api/conversations/{session_id}/invoice-imports
POST   /api/conversations/{session_id}/invoice-imports/{message_id}/expense
POST   /api/conversations/{session_id}/csv-imports
```

The receipt expense endpoint accepts a positive `amount`, `currency`, `category` and ISO `occurred_on` date. It verifies the attachment belongs to the signed-in user's conversation, saves a negative transaction and links the two records in one commit. Retrying the same attachment returns the saved message. A matching debit on the same day in the same currency and amount returns HTTP 409 unless the user explicitly confirms a separate purchase with `confirm_duplicate: true`. Deleting a conversation leaves its recorded expenses in the transaction history.

CSV import history records an event only; it does not import the transactions a second time. The actual transaction rows remain in the existing transactions table, and the chat event stores the filename, counts, bounded preview, duplicate-row count, whether the exact file/mapping had already been imported, and row-level error examples. The transaction import endpoint fingerprints CSV contents plus column-mapping options and records that fingerprint in the same database transaction as added rows. Repeating the exact import is a no-op. For older imports without a fingerprint, exact-match transaction signatures (date, category, amount, currency, description) are compared with existing rows; matching occurrences are skipped and reported. Existing records are never removed or rewritten.

## 6. Important backend responsibilities

### Chat route

The chat route:

- authenticates requests
- retrieves memory
- loads onboarding context
- loads recent conversation context
- invokes orchestration
- enforces the agent tag/JSON contract while preserving paragraphs and list rows
- calculates/attaches metadata
- persists conversation state with explicit user-before-assistant timestamps

Conversation history uses a deterministic role tie-break for legacy messages with equal timestamps (user turn before assistant reply). The budget specialist reports no matching category expenses rather than falling back to an unrelated budget template. Investment model replies must include verified quote/SMA figures and, when present in the request, the investment amount; otherwise deterministic market-data prose is returned.

### Transaction route

Handles:

- transaction creation
- listing
- monthly summary
- CSV import
- CSV export

### Portfolio route

Handles stored holdings and current portfolio summaries.

### Invoice route

Handles parsing and PDF generation endpoints.

## 7. Services

Important service responsibilities include:

- market-data access through Yahoo Finance
- deterministic spending insights
- invoice parsing/extraction
- PDF generation

## 8. Database initialization

The current application initializes ORM tables through SQLAlchemy metadata.

A full production migration framework is not currently the primary database setup mechanism.

## 9. Authentication and security notes

- Access-token refresh is coordinated client-side and refresh tokens rotate on the backend. Keep refresh rotation atomic and regression-tested.
- Email verification and password-reset OTPs are stored as salted PBKDF2 hashes, not plaintext. During the migration, any legacy plaintext OTPs are cleared; existing pending codes become invalid and users must request fresh codes.
- Public registration and authentication flows use account/IP rate limiting; production and staging must configure shared Redis according to `docs/free-staging.md`.
- Runtime dependencies should be audited with `pip-audit -r requirements.txt`; CI runs the dependency audit.

## 10. Backend design rule

The backend should keep business-critical calculations close to the data source and outside the language model.

For example:

```text
Transaction rows → Python/SQL aggregation → financial result
                                     ↓
                               LLM explanation
```

rather than:

```text
Transaction rows → LLM guesses total
```
