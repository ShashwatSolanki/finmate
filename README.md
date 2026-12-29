# FinMate

<div align="center">

  <img src="https://raw.githubusercontent.com/ShashwatSolanki/ShashwatSolanki/main/assets/finmate-2.png" alt="FinMate project screenshot" width="920" />

  [![CI](https://github.com/ShashwatSolanki/finmate/actions/workflows/backend-tests.yml/badge.svg)](https://github.com/ShashwatSolanki/finmate/actions/workflows/backend-tests.yml)
  <a href="https://shashwatsolanki.github.io/ShashwatSolanki/#work">Portfolio preview &amp; project overview</a>

</div>

Multi-agent personal finance assistant: **FastAPI + PostgreSQL** backend, **React (Vite)** frontend, hybrid intent routing to three specialist agents, lightweight RAG memory, and optional local **Qwen2.5 + LoRA** inference.

## What it does

- **Auth** — register/login with bcrypt + JWT, email verification, password reset, Google OAuth, and automatic access-token refresh
- **Onboarding** — income, goals, risk, location stored as retrievable memory
- **Dashboard** — monthly income, expenses, cash flow, spending breakdowns, upcoming bills, unusual payments and net worth from entered balances
- **Transactions** — add, edit, search, filter and delete entries. Preview bank statements from text PDFs or import a CSV
- **Chat** — watch drafts stream, stop or resume replies, rate answers and explore spending charts by currency, date or category
- **Budgets & goals** — track category limits, estimate savings dates and schedule weekly, monthly, quarterly or yearly bills
- **Receipts** — find uploaded invoices, open the original chat and choose whether to save an expense
- **Investment** — ticker/company detection, Yahoo Finance data, portfolio grounding, risk-based allocation
- **Invoice** — chat-created drafts with PDF/CSV exports; PDF/image/invoice-CSV parsing; editable Invoice Studio; saved upload context for follow-up questions; receipt total/tax reconciliation warnings
- **Memory (RAG)** — PostgreSQL + sentence-transformer similarity search (not Chroma/pgvector)
- **UI** — dark mode, searchable conversations, pinned chats, finance pages and [Invoice Studio](docs/frontend.md#5-settings)
- **Chat import/export** — invoice/document and CSV import plus transaction/conversation export

## Architecture

```text
React UI
   │
   ▼
FastAPI API
   │
   ├── Authentication / user context
   ├── Chat / conversations
   ├── Transactions
   ├── Budgets
   ├── Portfolio
   └── Invoices
   │
   ▼
Context + Orchestration
   │
   ├── RAG retrieval
   ├── recent conversation context
   ├── onboarding context
   ├── hybrid specialist routing
   └── bounded agentic planning
   │
   ├──────────────┬───────────────┬───────────────┐
   ▼              ▼               ▼
 Budget        Investment       Invoice
 Agent         Agent            Agent
   │              │               │
   ▼              ▼               ▼
PostgreSQL     Yahoo Finance    Invoice services
transactions   + holdings      + OCR + PDF/CSV
   │
   ├── MiniLM + cosine memory
   └── optional Qwen2.5-1.5B LoRA
```

### Core design principle

Deterministic code and stored financial data are authoritative for operations such as transaction aggregation, portfolio valuation, invoice totals, routing safeguards and exports. The local LLM is an optional generation/synthesis layer with deterministic fallbacks.

Try “Spending yesterday”, then “What about food?” and “And last month?” in the same chat. Select **Show shares** on a multi-category answer or open the linked expenses for that period. For a personalized savings scenario, enter your monthly income, record current expenses and set a monthly goal contribution in **Budgets & goals**. Ask “How can I save more?” See the [AI guide](docs/ai-system.md) and [evaluation results](docs/evaluation.md) for limitations.

The current agentic workflow is **bounded**, not a recursive AutoGPT loop.

## Prerequisites

- Docker Desktop (or Docker Engine) for PostgreSQL
- Python 3.11+
- Node.js 20+

## Quick start

### 1. Start PostgreSQL

From the repository root:

```bash
docker compose up -d
```

### 2. Start the FastAPI backend

Open a terminal in the repository root:

```bash
cd backend
python -m venv .venv
```

Install dependencies and create the local environment file.

**Windows (PowerShell):**

```powershell
.venv\\Scripts\\python -m pip install -r requirements.txt
copy .env.example .env
.venv\\Scripts\\python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

**macOS / Linux:**

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Keep this terminal running.

### 3. Start the React frontend

Open a **second terminal** from the repository root:

```bash
cd frontend
npm install
npm run dev
```

- Frontend: http://127.0.0.1:5173
- Backend API: http://127.0.0.1:8000
- Interactive API docs: http://127.0.0.1:8000/docs

Both the backend and frontend must be running. For configuration and troubleshooting, see [Development](docs/development.md).

## Local LLM

The local adapter is based on **Qwen/Qwen2.5-1.5B-Instruct** with LoRA.

Current adapter configuration:

| Parameter | Value |
|---|---:|
| LoRA rank | 16 |
| LoRA alpha | 32 |
| LoRA dropout | 0.05 |
| Target modules | `q_proj`, `v_proj` |

The model is optional. Enable it with:

```env
FINMATE_USE_LLM=true
```

If model loading or generation fails, deterministic specialist paths remain available.

## Documentation

The README is the single entry point. Detailed technical material is organized by subsystem rather than stored in one large documentation file.

| Document | Purpose |
|---|---|
| [Architecture](docs/architecture.md) | System architecture and end-to-end request flow |
| [AI & ML](docs/ai-system.md) | QLoRA model, inference and training relationship |
| [Agents](docs/agents.md) | Budget, Investment, Invoice, routing, orchestration and confidence |
| [RAG & Memory](docs/rag.md) | Embeddings, retrieval, context construction and memory |
| [Backend](docs/backend.md) | FastAPI, PostgreSQL, authentication, services and APIs |
| [Security](docs/security.md) | Dependency audits, upload limits, OTP handling, deployment security and known residual risks |
| [Invoice System](docs/invoice-system.md) | Invoice parsing, OCR, Invoice Studio and PDF/CSV exports |
| [Frontend](docs/frontend.md) | React/Vite pages, components and API integration |
| [Evaluation & Testing](docs/evaluation.md) | Unit/integration tests, RAG evaluation and AI regression |
| [Development](docs/development.md) | Local setup, configuration and troubleshooting |
| [Free-tier staging](docs/free-staging.md) | Isolated Render + Neon + Upstash + Resend staging setup, cost limits and validation checklist |

### Recommended reading order

**New developer:** Architecture → Backend → AI & ML → RAG → Agents → Invoice → Frontend → Evaluation → Development

**Viva/presentation:** Architecture → AI & ML → RAG → Agents → Evaluation

## Training

For full-dataset retraining, follow the [training kit guide](training/retrain/README.md). Build the bundle with `python training/retrain/prepare.py` and open the [Colab notebook](training/colab/FinMate_Retrain.ipynb). It trains separate 1.5B and 3B adapters, resumes interrupted runs and compares candidates against the existing 1.5B adapter.

## Important implementation notes

- RAG currently uses PostgreSQL `MemoryChunk` rows, `all-MiniLM-L6-v2` embeddings and cosine similarity.
- The chat retrieval path uses a capped recent memory set and top-k semantic retrieval.
- The agentic workflow is bounded to a maximum of 3 specialist steps by default.
- A recursive `plan → act → observe → re-plan` loop is future work.
- Portfolio analysis is grounded in stored holdings and market-data services.
- Invoice responses preserve structured artifacts for PDF/CSV export.
- Confidence is an explainable heuristic, not a calibrated probability.
- Authentication supports JWT access/refresh tokens, automatic refresh-token rotation after expiry, email verification, password reset, and Google OAuth.
- Invoice uploads are bounded to 12 MiB and validated from file contents; images above 25 megapixels are rejected before OCR.
- See [Security](docs/security.md) for dependency-audit instructions and security configuration notes.
- Budgets support authenticated CRUD through `/api/budgets`, with category, positive-amount, date-period, and user-ownership validation.

## Source-of-truth rule

Documentation describes the implementation that actually exists in the repository.

When a module changes:

1. update the corresponding document in `docs/`
2. update [Architecture](docs/architecture.md) if the system flow changes
3. update [Evaluation & Testing](docs/evaluation.md) if tests or evaluation behavior changes
4. update this README when setup or user-visible functionality changes

Avoid duplicating detailed implementation material across multiple files.

## Project structure

```text
finmate/
├── backend/
│   ├── app/
│   │   ├── agents/
│   │   ├── api/
│   │   ├── db/
│   │   ├── invoice/
│   │   ├── ml/
│   │   ├── rag/
│   │   ├── security/
│   │   └── services/
│   ├── scripts/
│   └── tests/
├── frontend/
│   └── src/
├── training/
│   ├── data/
│   ├── scripts/
│   └── colab/
├── docs/
│   ├── architecture.md
│   ├── ai-system.md
│   ├── agents.md
│   ├── rag.md
│   ├── backend.md
│   ├── invoice-system.md
│   ├── frontend.md
│   ├── evaluation.md
│   ├── security.md
│   ├── development.md
│   └── free-staging.md
├── render.yaml
├── docker-compose.yml
├── package.json
└── README.md
```
