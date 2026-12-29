"""Offline supervised tuning or DPO on curated examples. Writes a separate PEFT adapter."""
import argparse
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def examples(path):
    system = json.loads((ROOT / "training/data/example_sft.jsonl").read_text(encoding="utf-8").splitlines()[0])["messages"][0]
    for line in path.read_text(encoding="utf-8").splitlines():
        pair = json.loads(line)
        if not all(pair[key].strip() for key in ("chosen", "rejected", "prompt")) or pair["chosen"] == pair["rejected"]:
            raise ValueError("Each preference needs a prompt and two distinct nonempty answers.")
        prompt = [system, {"role": "user", "content": pair["prompt"]}]
        # Give both candidates identical formatting so preference depends on content.
        tail = json.dumps({"intent":"budget_plan","steps":["Review supplied facts"],"tools_needed":[]})
        answers = ["[AGENT: BUDGET]\n\n" + pair[k] + "\n\n" + tail for k in ("chosen","rejected")]
        yield prompt, answers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "training/data/coaching_preferences.jsonl")
    parser.add_argument("--adapter", type=Path, default=ROOT / "backend/app/ml/finmate-lora")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--mode", choices=["sft","dpo"], default="dpo")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--last-layers", type=int, default=2)
    parser.add_argument("--lr", type=float, default=1e-5)
    args = parser.parse_args()
    pairs = list(examples(args.data))[:args.limit]
    if not pairs or args.last_layers < 1 or not 0 < args.lr <= .001:
        parser.error("Check training data, layer count and learning rate.")
    if args.output.exists() or args.adapter.resolve() in args.output.resolve().parents:
        parser.error("Choose a new directory outside the input adapter.")
    import torch
    from peft import PeftConfig, PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.manual_seed(42)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cpu":
        torch.set_num_threads(min(4, torch.get_num_threads()))
    base = PeftConfig.from_pretrained(str(args.adapter)).base_model_name_or_path
    tokenizer = AutoTokenizer.from_pretrained(base, local_files_only=True)
    backbone = AutoModelForCausalLM.from_pretrained(base, local_files_only=True, torch_dtype="auto")
    model = PeftModel.from_pretrained(backbone, str(args.adapter), is_trainable=True).to(device)
    # Disable dropout for reproducible reference scores. Gradients stay enabled.
    model.eval()
    start = max(0, model.config.num_hidden_layers - args.last_layers)
    for name, param in model.named_parameters():
        if param.requires_grad and not any(f".layers.{i}." in name for i in range(start, model.config.num_hidden_layers)):
            param.requires_grad_(False)
    params = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=args.lr, weight_decay=0)

    def score(prompt, answer):
        text = tokenizer.apply_chat_template(prompt, tokenize=False, add_generation_prompt=True)
        prefix = tokenizer.encode(text, add_special_tokens=False)
        completion = tokenizer.encode(answer, add_special_tokens=False) + [tokenizer.eos_token_id]
        ids = torch.tensor([prefix + completion], device=device)
        labels = ids.clone()
        labels[:, :len(prefix)] = -100
        loss = model(input_ids=ids, labels=labels, use_cache=False).loss
        return -loss * len(completion) if args.mode == "dpo" else -loss

    # Cache the original adapter's log ratios before changing any weights.
    if args.mode == "dpo":
        with torch.no_grad():
            reference = [(score(p,a)-score(p,b)).item() for p,(a,b) in pairs]
    for index, (prompt,(chosen,rejected)) in enumerate(pairs):
        optimizer.zero_grad(set_to_none=True)
        preferred = score(prompt,chosen)
        if args.mode == "dpo":
            margin = preferred - score(prompt,rejected) - reference[index]
            loss = -torch.nn.functional.logsigmoid(0.1 * margin)
        else:
            loss = -preferred
        if not math.isfinite(loss.item()):
            raise ValueError("Non-finite training loss")
        loss.backward()
        torch.nn.utils.clip_grad_norm_(params, 1.0, error_if_nonfinite=True)
        optimizer.step()
        print(f"{args.mode} {index+1}/{len(pairs)} loss={loss.item():.5f}", flush=True)
    args.output.mkdir(parents=True, exist_ok=False)
    model.save_pretrained(args.output, safe_serialization=True)
    tokenizer.save_pretrained(args.output)


if __name__ == "__main__":
    main()
