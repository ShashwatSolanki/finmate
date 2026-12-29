# AI & ML System

## 1. Purpose

FinMate uses a small local language model alongside specialist agents that calculate financial figures from saved records.

### Spending and coaching

The assistant resolves short follow-ups against the latest assistant message in the same conversation. For example, ask “How much did I spend on food yesterday?” and then “And last week?” The second turn retains the food category. It also recognizes common Hinglish phrases such as “Is mahine khane pe kitna kharch kiya?” Calendar weeks start on Monday. Explicit dates support ISO and day-first formats, with both endpoints included.

The server looks up recorded amounts, budgets, goals, bills and entered balances for the authenticated account. For a small set of ambiguous account questions the model can select a read-only lookup from a fixed list. An unknown choice prompts clarification. The model cannot choose an account or supply a database query.

For personal coaching, constrained decoding allows the model to request a combination of goals, bills, limits and net worth. Explicit requests still trigger the relevant reads when the selector abstains or fails. The planner sends at most three entries per selected source for context. It calculates the full same-currency goal scenario independently, subtracting month-to-date debits and planned contributions from stated monthly income. Contributions are capped at each goal's remaining amount. Scheduled bills may already be recorded, so they are never subtracted again automatically.

“How much have I saved this month?” uses net recorded cash flow, with credits and debits required in each currency. Transfers can distort this estimate. Direct spending totals and explicit goal subtraction bypass generation. The budget agent separates date parsing, intent detection, ledger queries, account tools and arithmetic into `periods.py`, `spending_intent.py`, `spending_records.py`, `account_tools.py` and `budget_math.py`.

Budget coaching uses relevant saved plans and checks the generated text for unsupported monetary amounts and missed constraints. These checks are heuristic. A rejected answer can fall back to targeted guidance. Response details include the source, prompt version and processing time. Model-backed responses include the base model and adapter file timestamp where available. Feedback is stored with the answer and is never automatically used for training.

The chat shows the verified monthly savings calculation while the model prepares advice. Only validated advice is appended. Other model answers can stream provisional drafts. Relative day and week counts are rolling and include today. A request for the last three months covers three complete calendar months.

## 2. Base model

The runtime adapter is based on:

```text
Qwen/Qwen2.5-1.5B-Instruct
```

The project uses PEFT LoRA adapters.

Current adapter configuration includes:

| Parameter | Value |
|---|---:|
| LoRA rank | 16 |
| LoRA alpha | 32 |
| LoRA dropout | 0.05 |
| Target modules | q_proj, v_proj |
| Task | Causal language modeling |

Runtime model files live under:

```text
backend/app/ml/finmate-lora/
```

## 3. Runtime inference

The main implementation is:

```text
backend/app/ml/finmate.py
```

The loader:

1. resolves the configured adapter directory
2. reads `adapter_config.json`
3. identifies the base model
4. loads the tokenizer
5. loads the base causal language model
6. attaches the PEFT adapter
7. applies the tokenizer chat template when available
8. generates with sampling disabled
9. post-processes the output
10. enforces the FinMate response shape

The adapter is optional. When model loading or generation fails, deterministic specialist logic remains available.

The bundled adapter resolves relative to the backend package. Concurrent chats share one model load. CPU inference preserves the checkpoint precision. If `HF_HUB_CACHE` is unset and the base model already exists under `TRANSFORMERS_CACHE`, the loader reuses that copy for the weights and tokenizer. The embedding model also checks this cache unless it has its own override.

Use the versions in `backend/requirements.txt`. The older combination of Transformers 4.57.6 and CPU PyTorch 2.12.1 can terminate the Windows process while loading weights. FinMate skips generation on that combination and logs the required update. From the backend directory, run `.venv\Scripts\python.exe -m pip install -r requirements.txt` and restart the backend after updating.

## 4. Training assets

Training-related material lives under:

```text
training/
├── data/
├── scripts/
├── retrain/
└── colab/
```

The [full retraining kit](../training/retrain/README.md) rebuilds the 28,100-row training corpus into cleaned and extended splits. The [Colab notebook](../training/colab/FinMate_Retrain.ipynb) trains separate 1.5B and 3B adapters, saves progress in Drive and evaluates the original adapter alongside both candidates. The existing adapter stays active until explicitly replaced.

The runtime documentation intentionally does not duplicate the complete training notebook. Training implementation details belong with the training assets.

## 5. Why a small model

The 1.5B model is suitable for a local/demo-oriented application because it has a smaller memory and compute footprint than larger instruction models.

The project can therefore demonstrate:

- local inference
- PEFT/LoRA
- structured generation
- fallback behavior

without making the entire application dependent on a hosted proprietary model.

## 6. Model limitations

Generated text is not treated as the authoritative source for:

- transaction totals
- portfolio valuation
- invoice totals
- persisted user state

Those values are calculated from application data and tools.

This distinction is important when explaining the system during a viva: the LLM is an intelligence/generation component, not the database.
