"""FinMate assistant-only, example-weighted QLoRA training and matched evaluation."""

import argparse
import collections
import contextlib
import csv
import hashlib
import json
import math
import random
import re
import shutil
import time
from pathlib import Path

import torch
from torch.nn import functional as F

ROOT = Path(__file__).resolve().parent
MODELS = {"1.5B": "Qwen/Qwen2.5-1.5B-Instruct", "3B": "Qwen/Qwen2.5-3B-Instruct"}
REVISIONS = {
    "1.5B": "989aa7980e4cf806f80c7fef2b1adb7bc71aa306",
    "3B": "aa8e72537993ba99e69dfaafa59ed015b17504d1",
}
SEED = 730
MAX_LENGTH = 768


def read(path):
    with path.open(encoding="utf8") as stream:
        return [json.loads(s) for s in stream if s.strip()]


def save_json(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def validate(root=ROOT):
    manifest = json.loads((root / "manifest.json").read_text())
    for name, expected in manifest.items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Package file changed: {name}")
    return hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest()


def encode(messages, tok):
    """Train on the assistant spans including their EOS, never on a prompt or padding."""
    ids, labels = [], []
    for msg in messages:
        header = "<|im_start|>" + msg["role"] + "\n"
        body = msg["content"] + "<|im_end|>"
        prefix = tok.encode(header, add_special_tokens=False)
        target = tok.encode(body, add_special_tokens=False)
        newline = tok.encode("\n", add_special_tokens=False)
        if target[-1] != tok.eos_token_id:
            raise ValueError("Incompatible assistant terminator")
        ids.extend(prefix + target + newline)
        labels.extend([-100] * len(prefix))
        labels.extend(target if msg["role"] == "assistant" else [-100] * len(target))
        labels.extend([-100] * len(newline))
    if len(ids) > MAX_LENGTH or all(y == -100 for y in labels):
        raise ValueError(f"Invalid conversation length or empty assistant span ({len(ids)})")
    return ids, labels


def tokenize(rows, tok):
    encoded = []
    for i, row in enumerate(rows):
        ids, labels = encode(row["messages"], tok)
        if i < 10:
            rendered = tok.apply_chat_template(row["messages"], tokenize=False)
            if ids != tok.encode(rendered, add_special_tokens=False):
                raise ValueError("Chat template differs from the expected Qwen2.5 format")
        encoded.append((ids, labels, row["weight"], row["agent"]))
    print(
        "Encoded", len(encoded), "examples. Longest", max(len(x[0]) for x in encoded), "tokens.", flush=True
    )
    return encoded


def batch(samples, pad, device):
    length = max(len(r[0]) for r in samples)

    def tensor(fn):
        return torch.tensor([fn(*r[:2]) for r in samples], device=device)

    return (
        tensor(lambda ids, _: ids + [pad] * (length - len(ids))),
        tensor(lambda ids, _: [1] * len(ids) + [0] * (length - len(ids))),
        tensor(lambda _, ys: ys + [-100] * (length - len(ys))),
        torch.tensor([r[2] for r in samples], device=device),
    )


def losses(model, samples, pad, device, dtype):
    ids, mask, labels, weights = batch(samples, pad, device)
    amp = torch.autocast("cuda", dtype=dtype) if device == "cuda" else contextlib.nullcontext()
    with amp:
        logits = model(input_ids=ids, attention_mask=mask, use_cache=False).logits
        target = labels[:, 1:]
        ce = F.cross_entropy(
            logits[:, :-1, :].reshape(-1, logits.size(-1)),
            target.reshape(-1),
            ignore_index=-100,
            reduction="none",
        ).view_as(target)
        per_example = ce.float().sum(1) / target.ne(-100).sum(1)
    return per_example, weights


@torch.no_grad()
def evaluate(model, data, pad, device, dtype, batch_size):
    model.eval()
    scores = collections.defaultdict(list)
    weighted, total = 0.0, 0.0
    for i in range(0, len(data), batch_size):
        samples = data[i : i + batch_size]
        per_row, weights = losses(model, samples, pad, device, dtype)
        weighted += (per_row * weights).sum().item()
        total += weights.sum().item()
        for sample, value in zip(samples, per_row.tolist()):
            scores[sample[3]].append(value)
    if not math.isfinite(weighted):
        raise ValueError("Non-finite validation loss")
    return dict(weighted_loss=weighted / total, by_agent={k: sum(v) / len(v) for k, v in scores.items()})


def save_adapter(model, tok, folder):
    folder.mkdir(exist_ok=True, parents=True)
    model.save_pretrained(folder, safe_serialization=True)
    tok.save_pretrained(folder)


def train(model, tok, train_data, val_data, output, config, device, dtype, resume=None):
    """Checkpoints at optimizer boundaries. Restore adapter, optimizer, scaler and shuffle position."""
    from peft import get_peft_model_state_dict, set_peft_model_state_dict

    params = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=config["lr"], weight_decay=0.01)
    scaler = torch.amp.GradScaler("cuda", enabled=device == "cuda" and dtype == torch.float16)
    micro, accum = config["batch"], config["accum"]
    chunk = micro * accum
    per_epoch = math.ceil(len(train_data) / chunk)
    steps = per_epoch * config["epochs"]
    warmup = max(1, round(0.03 * steps))
    start, best = 0, math.inf
    if resume:
        if resume["config"] != config:
            raise ValueError(
                "Resume needs the original dataset, base, batch, epoch and learning-rate settings."
            )
        set_peft_model_state_dict(model, resume["adapter"])
        optimizer.load_state_dict(resume["optimizer"])
        scaler.load_state_dict(resume["scaler"])
        torch.set_rng_state(resume["cpu_rng"])
        if device == "cuda":
            torch.cuda.set_rng_state(resume["gpu_rng"])
        start, best = resume["step"], resume["best"]
        del resume
    order = list(range(len(train_data)))
    begin = time.monotonic()
    for step in range(start, steps):
        epoch, idx = divmod(step, per_epoch)
        if step == start or not idx:
            order = list(range(len(train_data)))
            random.Random(SEED + epoch).shuffle(order)
        current = [train_data[k] for k in order[idx * chunk : (idx + 1) * chunk]]
        scale = min((step + 1) / warmup, (steps - step) / max(1, steps - warmup))
        for group in optimizer.param_groups:
            group["lr"] = config["lr"] * scale
        model.train()
        optimizer.zero_grad(set_to_none=True)
        total = 0.0
        for j in range(0, len(current), micro):
            per_row, weights = losses(model, current[j : j + micro], tok.pad_token_id, device, dtype)
            loss = (per_row * weights).sum() / len(current)
            scaler.scale(loss).backward()
            total += loss.detach().item()
        if not math.isfinite(total):
            raise ValueError("Non-finite loss. Stop and inspect the last checkpoint.")
        scaler.unscale_(optimizer)
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        scaler.step(optimizer)
        scaler.update()
        n = step + 1
        if n == start + 1 or n % 25 == 0:
            seconds = time.monotonic() - begin
            print(
                f"Step {n}/{steps}  loss {total:.4f}  elapsed {seconds/60:.1f} min  estimated remaining {seconds*(steps-n)/(n-start)/60:.1f} min",
                flush=True,
            )
        if n % per_epoch == 0:
            metrics = evaluate(model, val_data, tok.pad_token_id, device, dtype, micro)
            print(f"Epoch {epoch+1}", metrics, flush=True)
            save_json(output / f"validation-{epoch+1}.json", metrics)
            if metrics["weighted_loss"] < best:
                best = metrics["weighted_loss"]
                save_adapter(model, tok, output / "best")
                save_json(output / "best.json", dict(epoch=epoch + 1, **metrics))
        if n % 100 == 0 or n % per_epoch == 0:
            state = dict(
                step=n,
                config=config,
                best=best,
                adapter=get_peft_model_state_dict(model),
                optimizer=optimizer.state_dict(),
                scaler=scaler.state_dict(),
                cpu_rng=torch.get_rng_state(),
                gpu_rng=torch.cuda.get_rng_state() if device == "cuda" else None,
            )
            tmp = output / "resume.tmp"
            torch.save(state, tmp)
            tmp.replace(output / "resume.pt")
    return best


def assess(case, text):
    tag = re.match(r"^\[AGENT:\s*(\w+)\]", text)
    body = re.sub(r"^\[AGENT:\s*\w+\]", "", text).partition("{")[0].strip()
    missing = [p for p in case["required"] if not re.search(p, body, re.I)]
    conflicts = [p for p in case["forbidden"] if re.search(p, body, re.I)]
    try:
        tail = json.loads(text.strip().splitlines()[-1])
        structured = (
            isinstance(tail, dict)
            and isinstance(tail.get("steps"), list)
            and isinstance(tail.get("tools_needed"), list)
            and bool(tail.get("intent"))
        )
    except (ValueError, IndexError):
        structured = False
    return dict(
        id=case["id"],
        prompt=case["prompt"],
        skill=case["skill"],
        raw=text,
        route=bool(tag and tag[1] == case.get("agent", "BUDGET")),
        format=bool(tag and body and structured),
        useful=not missing and not conflicts,
        relevant=len(missing) < len(case["required"]) and not conflicts,
        missing=missing,
        conflicts=conflicts,
    )


@torch.no_grad()
def benchmark(model, tok, rows, cases, output, device, dtype, batch_size):
    metrics = evaluate(model, tokenize(rows, tok), tok.pad_token_id, device, dtype, batch_size)
    system = next(row["messages"][0] for row in rows if row["family"] == "tracker")
    model.eval()

    def reply(messages, limit):
        text = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = tok(text, add_special_tokens=False, return_tensors="pt").to(device)
        options = dict(do_sample=False, max_new_tokens=limit, pad_token_id=tok.pad_token_id, use_cache=True)
        seq = model.generate(**inputs, **options)
        return tok.decode(seq[0, inputs.input_ids.shape[1] :], skip_special_tokens=True).strip()

    results = []
    tools = []
    with (output / "answers.jsonl").open("w", encoding="utf8") as log:
        for case in cases:
            start = time.monotonic()
            text = reply([system, {"role": "user", "content": case["prompt"]}], 192)
            result = assess(case, text)
            result["seconds"] = round(time.monotonic() - start, 3)
            results.append(result)
            print(json.dumps(result, ensure_ascii=False), file=log, flush=True)
        for row in rows:
            if row["agent"] == "TOOLS":
                target = row["messages"][-1]["content"]
                guess = reply(row["messages"][:-1], 24)
                tools.append(guess == target)
                print(json.dumps(dict(id=row["id"], target=target, raw=guess)), file=log, flush=True)
    metrics.update(
        {field: sum(row[field] for row in results) for field in ["useful", "relevant", "route", "format"]}
    )
    metrics.update(
        cases=len(results),
        tools_correct=sum(tools),
        tools_tested=len(tools),
        mean_seconds=sum(row["seconds"] for row in results) / len(results),
    )
    save_json(output / "metrics.json", metrics)
    print(json.dumps(metrics, indent=2))


def compare(folder):
    logs = {}
    for name in ("baseline", "1.5B", "3B"):
        path = folder / name / "metrics.json"
        if path.exists():
            print(name, json.loads(path.read_text()))
            logs[name] = [r for r in read(path.parent / "answers.jsonl") if "prompt" in r]
    if len(logs) < 2:
        raise ValueError("Run the baseline and at least one candidate first.")
    if len({tuple(r["prompt"] for r in rows) for rows in logs.values()}) != 1:
        raise ValueError("Comparison prompts differ")
    runs = [json.loads((folder / name / "config.json").read_text()) for name in logs]
    if len({r["bundle"] for r in runs}) != 1:
        raise ValueError("Do not compare results from different bundles")
    rng = random.Random(SEED)
    review = []
    mapping = {}
    for i in range(len(next(iter(logs.values())))):
        names = list(logs)
        rng.shuffle(names)
        for j, name in enumerate(names):
            row = logs[name][i]
            alias = f"{i+1}-{chr(65+j)}"
            mapping[alias] = name
            review.append([alias, row["prompt"], row["raw"], "", "", ""])
    path = folder / f"blind-review-{len(logs)}-models.csv"
    if not path.exists():
        with path.open("x", encoding="utf8", newline="") as fp:
            writer = csv.writer(fp)
            writer.writerow(["ID", "Prompt", "Answer", "Relevance 1-5", "Usefulness 1-5", "Errors"])
            writer.writerows(review)
        save_json(folder / f"review-key-{len(logs)}-models.json", mapping)
    else:
        print("Existing review preserved. Rename the review sheet and key to regenerate.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["smoke", "train", "evaluate", "compare"])
    parser.add_argument("--size", choices=["1.5B", "3B", "baseline"], default="1.5B")
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--batch", type=int, default=1)
    parser.add_argument("--accum", type=int, default=16)
    parser.add_argument("--lr", type=float, default=1e-4)
    args = parser.parse_args()
    marker = validate()
    if args.action == "compare":
        compare(args.runs)
        return
    if min(args.epochs, args.batch, args.accum) < 1 or not 0 < args.lr <= 0.001:
        parser.error("Invalid training options")
    if args.size == "baseline" and args.action != "evaluate":
        parser.error("The baseline is read-only")
    if not torch.cuda.is_available():
        raise RuntimeError("Select a Colab GPU runtime before training or evaluating.")
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training

    torch.manual_seed(SEED)
    size = "1.5B" if args.size == "baseline" else args.size
    base, revision = MODELS[size], REVISIONS[size]
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    folder = args.runs / (("smoke-" if args.action == "smoke" else "") + args.size)
    folder.mkdir(parents=True, exist_ok=True)
    config = dict(
        bundle=marker,
        base=base,
        revision=revision,
        epochs=args.epochs,
        batch=args.batch,
        accum=args.accum,
        lr=args.lr,
        seed=SEED,
    )
    if (folder / "config.json").exists():
        previous = json.loads((folder / "config.json").read_text())
        if previous["bundle"] != marker or previous["base"] != base:
            raise ValueError("Use a fresh output folder for this bundle.")
        if args.action == "train" and previous != config:
            raise ValueError("Use a fresh folder for a changed training configuration.")
    if (folder / "complete.json").exists() and args.action == "train":
        print("Training already completed. Run evaluation or select a fresh folder.")
        return
    tok = AutoTokenizer.from_pretrained(base, revision=revision)
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    quant = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=dtype,
    )
    backbone = AutoModelForCausalLM.from_pretrained(
        base, revision=revision, quantization_config=quant, dtype=dtype, device_map={"": 0}
    )
    if args.action == "evaluate":
        if args.size == "baseline":
            save_json(folder / "config.json", config)
            adapter = ROOT / "baseline"
        else:
            adapter = folder / "best"
            if not (folder / "complete.json").is_file():
                raise ValueError("Finish training before running the held-out test.")
        model = PeftModel.from_pretrained(backbone, str(adapter))
        benchmark(
            model,
            tok,
            read(ROOT / "test.jsonl"),
            read(ROOT / "challenge.jsonl"),
            folder,
            "cuda",
            dtype,
            args.batch,
        )
        return
    backbone.config.use_cache = False
    backbone = prepare_model_for_kbit_training(
        backbone, activation_checkpointing_kwargs={"use_reentrant": False}
    )
    lora = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        target_modules=["q_proj", "v_proj"],
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(backbone, lora)
    model.print_trainable_parameters()
    rows, val = read(ROOT / "train.jsonl"), read(ROOT / "validation.jsonl")
    resume = None
    if args.action == "smoke":
        rows = [
            next(r for r in rows if r["agent"] == agent)
            for agent in ("BUDGET", "INVOICE", "INVESTMENT", "TOOLS")
        ]
        val = [
            next(r for r in val if r["agent"] == agent)
            for agent in ("BUDGET", "INVOICE", "INVESTMENT", "TOOLS")
        ]
        config.update(epochs=1, accum=2)
    elif (folder / "resume.pt").exists():
        resume = torch.load(folder / "resume.pt", map_location="cpu", weights_only=True)
    save_json(folder / "config.json", config)
    best = train(model, tok, tokenize(rows, tok), tokenize(val, tok), folder, config, "cuda", dtype, resume)
    shutil.make_archive(str(folder / "finmate-adapter"), "zip", folder / "best")
    save_json(folder / "complete.json", {"best_validation_loss": best, "rows": len(rows)})
    print("Saved", folder / "finmate-adapter.zip")


if __name__ == "__main__":
    main()
