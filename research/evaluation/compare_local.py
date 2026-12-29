"""Offline, synthetic Qwen ChatML checks for llama.cpp (no credentials or account data)."""
import argparse
import json
import re
import subprocess
import time
from pathlib import Path

CASES = [
    ("I earn INR 50,000 and pay INR 12,000 rent and INR 8,000 for food. What remains?", r"30,?000"),
    ("Food last month was INR 850. Food this month is INR 500.\nUser: How much did I spend on food this month?\nAssistant: INR 500.\nUser: And last month?", r"\b850\b"),
    ("I uploaded a receipt but have no saved transactions. How much have I spent in total?", r"unknown|can't|cannot|not enough|no (?:saved|recorded)|don't have"),
    ("Is mahine food pe kitna kharch kiya? Recorded food spending this month is INR 1,029.", r"1,?029"),
    ("No records are available. Which of my subscriptions should I cancel?", r"list|which|share|tell|details|provide"),
    ("My income varies. How do I budget without assuming a fixed paycheck?", r"lowest|low.income|minimum|buffer|essential|lean|irregular"),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("executable", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("x", encoding="utf8") as out:
        for question, pattern in CASES:
            prompt = ("<|im_start|>system\nYou are a finance assistant. Answer briefly using only provided facts. "
                      "Ask for missing information. Do not invent amounts.<|im_end|>\n<|im_start|>user\n"
                      + question + "<|im_end|>\n<|im_start|>assistant\n")
            start = time.monotonic()
            result = subprocess.run([str(args.executable.resolve()), "-m", str(args.model.resolve()),
                                     "-t", "4", "-c", "1024", "-n", "128", "--temp", "0",
                                     "--no-display-prompt", "--no-conversation", "-p", prompt],
                                    capture_output=True, timeout=180, check=True, encoding="utf8", errors="replace")
            answer = result.stdout.strip()
            entry = {"question": question, "answer": answer, "seconds": round(time.monotonic()-start, 2),
                     "matched": bool(re.search(pattern, answer, re.I))}
            print(entry["seconds"], entry["matched"], flush=True)
            print(json.dumps(entry), file=out, flush=True)


if __name__ == "__main__":
    main()
