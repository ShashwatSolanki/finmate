# Agents & Orchestration

## 1. Specialist agents

FinMate currently has three specialist agents:

1. Budget Planner
2. Investment Analyser
3. Invoice Generator

Shared types are defined in:

```text
backend/app/agents/types.py
```

## 2. Hybrid routing

The normal intent classifier is implemented in:

```text
backend/app/agents/intent.py
```

It combines:

- regex/keyword signals
- sentence-embedding similarity
- prototype examples

The goal is to avoid relying on a single routing mechanism.

## 3. Routing safeguards

The orchestrator preserves authoritative selections.

Important safeguards include:

- explicit specialist selections are respected
- clear specialist intent can be selected before the general LLM path
- follow-up routing can preserve an ongoing specialist conversation
- an LLM-generated tag cannot silently override an already selected specialist
- invoice artifacts are preserved through agentic synthesis

## 4. Budget Agent

File:

```text
backend/app/agents/budget_planner.py
```

Typical workflow:

1. determine the requested calendar period or use the default 30-day lookback
2. load the user's transactions
3. determine currency
4. aggregate spending by category
5. calculate spending insights
6. add relevant RAG context
7. recognize category-total questions even when a category has no recent rows
8. calculate expense totals from debit transactions, grouped by currency
9. optionally generate a natural-language response for advice/general summaries
10. fall back to deterministic output if generation fails

General budget coaching can use the configured local model even for a new account. This requires `FINMATE_USE_LLM=true` and a loadable base model and adapter. The prompt states when expenses are missing. Arithmetic, ledger lookups and spending reports use recorded or explicitly supplied figures. A missing history does not establish a zero balance.

Coaching prompts keep the current question last. FinMate includes relevant prior user statements and keeps the latest exchange for a direct follow-up. Variable-income questions do not assume that an older saved salary is guaranteed. A percentage change or a past statement about hardship cannot activate the cash-emergency response on its own.

A short category summary shows totals by currency and any actual duplicate warnings. Ask for a transaction audit to include record counts, data coverage and duplicate-risk details. A user asking how to save with irregular income can receive coaching even without a transaction history. The Budget Planner falls back to guidance for that situation when the model only returns tool instructions or misses the income constraint.

For a category-total question with no matching expenses in the last 30 days, the agent reports the missing records and the reporting window. It must not replace the requested lookup with an unrelated income-based budget split. The transaction database remains the source of truth.

For category and month-over-month spending reports, an empty transaction set is reported as insufficient recorded data; it is not converted into a 50/30/20 budget recommendation. The 50/30/20 split is reserved for explicit budget-planning requests.

Budget category summaries and calendar-month comparisons are calculated deterministically from recorded debit transactions. Requests phrased as transaction audits, transaction counts, date-range reports, category totals, or duplicate reviews are explicitly routed to the deterministic report path before general LLM prose. When Auto mode appends specialist observations, Budget Planner strips those observations before interpreting intent, dates, amounts, income, and category references. Debit magnitudes are displayed as positive expenses, and report requests specify inclusive date ranges. Month-over-month changes use the previous two complete calendar months, with direction and percentage computed from positive expense totals. Budget-plan comparisons calculate income minus recorded expenses arithmetically, including a negative remainder when spending exceeds income; the result is labeled a simple remainder, not guaranteed investable surplus. Reports keep currencies separate and do not infer unrecorded transactions. Reports also flag exact-match duplicate-looking transaction groups using date, category, description, amount, and currency. Those rows remain included in totals and are never deleted or deduplicated automatically; users must confirm whether they are truly duplicates. The Investment Analyser preserves an explicitly stated investment currency; when it differs from a quoted stock's currency, it states that a verified exchange rate would be required for a share-count calculation rather than asking the user to repeat the currency or assuming a conversion.

## 5. Investment Agent

File:

```text
backend/app/agents/investment_analyser.py
```

The agent supports:

- ticker detection
- company-name-to-ticker mapping
- Yahoo Finance validation
- historical market data
- last close
- previous-session change
- percentage change
- 20-day SMA
- session/52-week ranges
- stored portfolio analysis
- risk-based allocation mode
- validation that generated replies include the requested ticker and verified close/SMA figures
- deterministic market-data fallback when generated prose omits the requested amount or quote facts

Portfolio questions are grounded in stored `InvestmentHolding` records. Market replies label the latest available trading session. Model output is accepted only when its visible prose covers verified market figures for the requested tickers; a valid agent tag/JSON shape alone is not enough. Raw tool/debug traces are rejected even if they contain the exact numbers, both in the orchestrator and at the chat API boundary. When a ticker is named alongside portfolio intent, the response retains the saved portfolio and explicitly states whether that ticker is already held. A financial-source audit that only mentions market quotes, without identifying a ticker or asking for an investment action, receives a provenance clarification instead of generic allocation advice. If the model omits required facts, the specialist returns a deterministic explanation built from fetched market data.

## 6. Invoice Agent

File:

```text
backend/app/agents/invoice_generator.py
```

The invoice agent supports natural-language invoice requests and structured line-item parsing.

It can preserve:

- invoice reference
- invoice payload
- parsed item count
- parsed total
- currency
- export actions

Expense-grounded invoice requests can use recent available transactions as line items. If the requested expense report has no matching recorded transaction data, the agent says so rather than returning a generic invoice-upload hint.

Natural-language invoice clauses that explicitly state a description, quantity, unit price, currency, and tax rate are parsed deterministically so every listed item is retained. In a combined request, an explicit new invoice takes priority over references to an older uploaded receipt. The export path rejects quantity × unit-price mismatches, line-item/subtotal mismatches, and subtotal-plus-tax/total mismatches with HTTP 422; it must not produce a PDF from inconsistent structured values. When the user refers to a receipt or invoice already uploaded in the conversation—including a financial-source audit that asks which figures came from an uploaded receipt—the agent retrieves the saved extracted invoice from recent conversation memory. This evidence-retrieval path does not create a new PDF unless the user explicitly requests invoice creation/export. Uploaded receipts and recorded transactions remain separate sources unless the user explicitly imports the receipt as a transaction.

## 7. Bounded agentic workflow

Implementation:

```text
backend/app/agents/agentic_orchestrator.py
```

The planner identifies requests spanning multiple domains. Its phrase-level signals include household/living/monthly costs for the budget domain and cautious or long-term allocation language tied to excess funds for investment intent. These heuristics are regression-tested because a missing domain signal can silently omit a specialist from a multi-domain plan.

Example:

```text
"Analyze my spending, tell me how much I can invest,
and generate an invoice for my expenses."
```

The plan can contain:

```text
Budget → Investment → Invoice
```

The default maximum is three specialist steps.

For each step:

1. select the specialist
2. execute it
3. capture the verified observation
4. pass prior observations to later specialists
5. continue until the bounded plan is complete

The final result is synthesized from the specialist observations.

## 8. Failure handling

A specialist failure is recorded rather than destroying successful observations.

If synthesis is weak or unavailable, deterministic synthesis preserves the specialist results.

If the complete agentic execution cannot produce useful observations, the normal orchestrator remains available as a fallback.

## 9. Confidence

Implementation:

```text
backend/app/agents/confidence.py
```

Confidence is an explainable heuristic, not a calibrated probability.

Current factors:

| Factor | Weight |
|---|---:|
| Execution success | 40% |
| Retrieval availability signal | 20% |
| Evidence signal | 25% |
| Response completeness | 15% |

Levels:

- high: ≥ 0.80
- medium: ≥ 0.60
- low: < 0.60

The metadata exposes the score, level, method and component factors.

## 10. Future recursive orchestration

A true loop such as:

```text
Goal
 ↓
Plan
 ↓
Act
 ↓
Observe
 ↓
Goal satisfied?
 ├─ yes → synthesize
 └─ no  → re-plan
```

is future work.

Do not document this as an existing feature.
