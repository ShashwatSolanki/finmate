# FinMate retraining kit

## Start in Colab

1. Open [Colab](https://colab.research.google.com/). Upload `FinMate_Retrain.ipynb` and select a GPU runtime.
2. Run the setup cells. Choose the supplied `FinMate-Colab.zip` when prompted and authorize your own Google Drive for checkpoint storage. The notebook caches the bundle in My Drive under `FinMate-v2`. No GitHub checkout, local FinMate server, login credentials or personal account data are needed.
3. Start with **1.5B** and run the smoke cell. Check for a finite validation loss. Then run training and evaluation. The first epoch covers all 26,904 training examples in 1,682 optimizer steps with the default effective batch of 16.
4. Switch the model selector to **3B** and rerun the configuration, smoke, training and evaluation cells. You can use a fresh GPU session for each model. Results go into separate folders. Reuse the same experiment name for the two models. Running the same completed configuration again leaves its adapter alone.
5. Run comparison. Check the raw answers, the blind review sheet, and the tool, formatting and numerical failures before deciding whether to promote an adapter. The current FinMate model stays unchanged.

Use a new experiment name for new settings. If Colab disconnects, open the notebook, select the same GPU runtime type and rerun the cells with the same settings. Training resumes at the latest saved optimizer step, every 100 steps or at epoch end. Checkpoints include optimizer and RNG state. Load only checkpoints you created. The adapter export is separate from the resume checkpoint. The smoke run has its own folder.

## What is in the ZIP

| File | Purpose |
| --- | --- |
| train.jsonl | 26,904 training conversations |
| validation.jsonl | 1,494 conversations for choosing the lowest weighted validation loss |
| test.jsonl | 1,495 conversations for a final comparison |
| challenge.jsonl | 22 additional prompts with expected and forbidden patterns |
| audit.json and lineage.jsonl | Source digests, counts, weights and the destination of every original line |
| baseline/ | The original 1.5B LoRA weights and configuration for evaluation only |
| manifest.json | SHA-256 digest for each packaged file |
| runner.py and requirements.txt | Training, validation, comparison and pinned Python libraries |

The original 28,100 conversations contained one duplicate prompt. A deterministic rebuild derives new replies from the question facts, repairs 500 damaged invoice separators and recomputes 487 inconsistent hourly totals. Currency-free tracker values stay currency-free. Indian household amounts use INR. Invoice dollar signs are treated as USD. The market examples are synthetic practice scenarios. The 4,500 original sample rows stay in the training split. The duplicate has one canonical example with two source-line references. The 1.5B and 3B candidates train from their respective instruction models, not from the old FinMate weights.

The cleaned corpus includes 1,260 new two-turn dialogues, 60 embedded history examples, 180 coaching scenarios, 10 clarifications, 272 read-only tool selection tasks and the 12 preferred coaching answers. No rejected answers are training targets. Some dialogue variants use Hinglish with English replies. Generated examples share patterns, so random held-out results can overstate how well the model handles unfamiliar requests. The challenge set includes 10 earlier evaluation prompts and 12 new cases. Keep it separate from training. No personal chat histories or raw bank files are packaged.

Each row includes `messages`, `agent`, `family`, `lang`, `group`, `id` and `weight`. Original rows include their one-based source line. Exact normalized opening prompts stay unique. Matching case variants are grouped, including embedded history and related tool prompts. Existing routing and quality prompts are reserved. The build uses the current app's system and tool prompts. Only assistant tokens and the assistant end markers contribute to loss.

Each epoch shuffles without replacement and uses every training example once. The weighted objective gives 30% each to budget, investment and invoice and 10% to tool selection. Within an agent, scenario families receive mass proportional to count raised to 0.65, capped at 0.18 times their row count to limit rare-family weights. This is an experiment. Compare it with the current model before deployment.

## Models and comparison

The notebook trains fresh rank-16 Q/V LoRA adapters using 4-bit NF4, double quantization, activation checkpointing and one epoch by default. Use a GPU runtime with enough free memory. Each step processes microbatches of one. Native CUDA PyTorch is preserved. The setup requires Python 3.11+ and PyTorch 2.6+. The base weights are downloaded on demand. Check the [1.5B model card](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct) and [3B research model card](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct) before distributing or using adapters outside research.

The same inference procedure evaluates each adapter including the baseline. Scores cover weighted test loss, per-agent loss, agent tag, output format, relevance and usefulness proxies, unconstrained exact tool matches and generation time. Pattern checks are approximate. They do not prove financial correctness. Runtime tool constraints, the database, OCR and RAG are outside this direct comparison. Score blind answers from 1 to 5 and record any invented balances, incorrect calculations or unsafe assumptions. Keep the original adapter until manual review and the application regression suite pass.

For a local trial extract the selected `finmate-adapter.zip` to a **new** directory, point `FINMATE_LORA_PATH` at that absolute directory for the trial process, and restart the backend. The backend loads the base model named in the adapter configuration. Training in four bits does not make the normal backend run in four bits. The larger model can require substantially more RAM. To roll back, remove the process override.

## Rebuild from the repository

From the project root, with Python 3.11 or later, run

```text
python training/retrain/prepare.py
python -m unittest discover -s training/retrain -p "test_*.py" -v
```

The build uses the standard library. Tests also use PyTorch, Transformers and PEFT from the backend environment. The bundle appears in `training/dist/finmate-v2/`. The notebook is in `training/colab/`. Keep both files together when sharing the training kit. The original small-sample notebook and CSV builder belong to the previous workflow.
