"""Hold-out conversational checks for a local adapter, plus a blind-review worksheet."""
import argparse
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

CASES = Path(__file__).with_suffix(".jsonl")


def assess(case, answer):
    missing = [p for p in case["required"] if not re.search(p, answer, re.I)]
    errors = [p for p in case["forbidden"] if re.search(p, answer, re.I)]
    on_topic = len(missing) < len(case["required"]) and not errors
    return {"relevance_proxy": on_topic, "usefulness_proxy": not missing and not errors,
            "missing": missing, "conflicts": errors, "human_usefulness_1_to_5": None,
            "human_relevance_1_to_5": None}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.adapter:
        os.environ["FINMATE_LORA_PATH"] = str(args.adapter.resolve())
    os.environ["HF_HUB_OFFLINE"] = "1"
    sys.path.insert(0, str(CASES.parents[2] / "backend"))
    import torch
    from app.ml import finmate

    torch.set_num_threads(min(torch.get_num_threads(), 4))
    cases = [json.loads(s) for s in CASES.read_text(encoding="utf8").splitlines()][:args.limit]
    results = []
    with args.output.open("x", encoding="utf8") as stream:
        for case in cases:
            start = time.monotonic()
            raw = finmate.generate(case["prompt"], max_new_tokens=100)
            text = re.sub(r"^\s*\[AGENT:[^\]]*\]", "", raw).partition("{")[0].strip()
            result = {**case, "response": text, "seconds": round(time.monotonic()-start, 2),
                      "version": finmate.model_version(), **assess(case, text)}
            results.append(result)
            print(json.dumps(result), file=stream, flush=True)
            print(case["id"], result["usefulness_proxy"], result["seconds"], flush=True)
    print({key: sum(r[key] for r in results) for key in ("relevance_proxy", "usefulness_proxy")})
    print("median seconds", statistics.median(r["seconds"] for r in results))


if __name__ == "__main__":
    main()
