"""Build a standalone Colab bundle from the frozen, complete FinMate JSONL."""

import argparse
import hashlib
import json
import random
import re
import shutil
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from corpus import DATA, INTENTS, ROOT, answer, clean, compact, key, normalize, record
from conversations import ONE, MANY, TOOLS, dialogues, selectors

HERE = Path(__file__).resolve().parent
BASELINE = ROOT / "backend/app/ml/finmate-lora"
SPLITS = ("train", "validation", "test")
MASS = {"BUDGET": 0.30, "INVESTMENT": 0.30, "INVOICE": 0.30, "TOOLS": 0.10}


def read(path):
    return [json.loads(s) for s in path.read_text(encoding="utf8").splitlines() if s.strip()]


def write(path, rows):
    with path.open("w", encoding="utf8", newline="\n") as out:
        for row in rows:
            out.write(compact(row) + "\n")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(row):
    msgs = row["messages"]
    assert [m["role"] for m in msgs] == ["system"] + ["user", "assistant"] * ((len(msgs) - 1) // 2)
    for msg in msgs:
        content = msg["content"]
        if not content.strip() or re.search(r"�|<\|(?:im_start|im_end|endoftext)\|>|[\x00-\x08]", content):
            raise ValueError(f"Bad text in {row['family']}")
    for msg in msgs[2::2]:
        text = msg["content"]
        if row["agent"] == "TOOLS":
            if msgs[0]["content"] == ONE:
                assert text in (*TOOLS, "none")
            else:
                assert msgs[0]["content"] == MANY
                chosen = json.loads(text)
                assert chosen == [k for k in TOOLS if k in chosen]
        else:
            tag, body, tail = text.split("\n\n")
            assert tag == "[AGENT: " + row["agent"] + "]" and body.strip()
            payload = json.loads(tail)
            assert payload["intent"] == INTENTS[row["agent"]] and payload["steps"]
            assert set(payload["tools_needed"]) <= {
                "list_transactions",
                "invoice_generator",
                "yfinance_lookup",
            }


def heldout():
    prompts = set()
    cases = read(ROOT / "research/evaluation/conversation_quality.jsonl") + read(HERE / "challenge.jsonl")
    for case in cases:
        prompts.add(normalize(case["prompt"]))
    for path in [*DATA.glob("eval_prompts_*.jsonl"), DATA / "final_ai_eval.jsonl"]:
        for r in read(path):
            prompts.add(normalize(r["message"]))
    return prompts, cases


def prepare(out):
    if not __debug__:
        raise RuntimeError("Run without -O so all dataset checks are enabled.")
    out.mkdir(parents=True, exist_ok=True)
    source = DATA / "finmate_train.jsonl"
    previous = {key(compact(r)) for r in read(DATA / "finmate_train_small.jsonl")}
    protected, cases = heldout()
    audit, old_groups, old_prompts = Counter(), set(), set()
    unique, mapping, groups = {}, [], defaultdict(list)

    def append(row, original=None, prior=False):
        verify(row)
        prompt = normalize(row["messages"][1]["content"])
        row["id"] = key(prompt)[:20]
        if prompt in protected or original in protected:
            raise ValueError(f"Reserved evaluation prompt found in {row['id']}")
        if prompt in unique:
            first = unique[prompt]
            if first["messages"] != row["messages"]:
                raise ValueError("Conflicting answers to the same prompt")
            audit["duplicates_removed"] += 1
        else:
            unique[prompt] = row
            groups[row["group"]].append(row)
        if prior:
            old_groups.add(unique[prompt]["group"])
        if "line" in row:
            mapping.append(
                {
                    "line": row["line"],
                    "id": row["id"],
                    "prior_sample": prior,
                    "duplicate": unique[prompt]["line"] != row["line"],
                }
            )

    with source.open(encoding="utf8") as stream:
        for number, line in enumerate(stream, 1):
            raw = json.loads(line)
            original = normalize(raw["messages"][1]["content"])
            prior = key(compact(raw)) in previous
            if prior:
                old_prompts.add(original)
            append(clean(number, raw, audit), original, prior)
            audit["source_rows"] += 1
            audit["prior_sample_rows"] += int(prior)
    assert audit["prior_sample_rows"] == len(previous) == 4500
    assert audit["source_rows"] == 28100
    for row in [*dialogues(), *selectors()]:
        append(row)
    # Positive preference responses are eligible for SFT. Never copy a rejected response.
    for pair in read(DATA / "coaching_preferences.jsonl"):
        assert pair["chosen"] != pair["rejected"]
        row = record(
            "BUDGET", "coaching", [(pair["prompt"], answer("BUDGET", pair["chosen"], "Check relevant facts"))]
        )
        append(row, prior=True)

    # Hold out entire related groups, with the 4,500 old prompts locked to training.
    families = defaultdict(list)
    assignment = {}
    for group, rows in groups.items():
        families[rows[0]["family"]].append(group)
    for family, keys in sorted(families.items()):
        available = sorted((g for g in keys if g not in old_groups), key=lambda g: key("v2:" + g))
        n = min(max(1, round(0.05 * len(keys))), len(available) // 2)
        for index, group in enumerate(available):
            assignment[group] = "validation" if index < n else "test" if index < 2 * n else "train"
    rows = {name: [] for name in SPLITS}
    by_id = {}
    for group, items in groups.items():
        name = assignment.get(group, "train")
        rows[name].extend(items)
        for item in items:
            if item["id"] in by_id:
                raise ValueError("ID collision")
            by_id[item["id"]] = name
    for item in mapping:
        item["split"] = by_id[item["id"]]
        assert not item["prior_sample"] or item["split"] == "train"
    write(out / "lineage.jsonl", mapping)
    write(out / "challenge.jsonl", cases)
    report = dict(
        audit=audit,
        source_sha256=digest(source),
        prior_sample_sha256=digest(DATA / "finmate_train_small.jsonl"),
        prior_sample_unique_prompts=len(old_prompts),
        reserved_prompts=len(protected),
        splits={},
    )
    rng = random.Random(730)
    for name, items in rows.items():
        rng.shuffle(items)
        agents = Counter(r["agent"] for r in items)
        families = Counter(r["family"] for r in items)
        # Within each agent, temper the largest scenario families while limiting tiny-family leverage.
        mass = {family: min(count**0.65, count * 0.18) for family, count in families.items()}
        totals = {
            a: sum(mass[f] for f in sorted({r["family"] for r in items if r["agent"] == a})) for a in agents
        }
        for r in items:
            a, f = r["agent"], r["family"]
            r["weight"] = round(len(items) * MASS[a] * mass[f] / totals[a] / families[f], 8)
        write(out / (name + ".jsonl"), items)
        report["splits"][name] = dict(
            rows=len(items),
            agents=agents,
            families=families,
            multi_turn=sum(len(x["messages"]) > 3 for x in items),
            hinglish=sum(x["lang"] == "hi-en" for x in items),
            weight_mass={
                a: round(sum(x["weight"] for x in items if x["agent"] == a) / len(items), 5) for a in agents
            },
        )
    (out / "audit.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf8", newline="\n"
    )
    return report


def bundle(out):
    files = {p.name: p for p in [out / (s + ".jsonl") for s in (*SPLITS, "challenge", "lineage")]}
    files["audit.json"] = out / "audit.json"
    for name in ["runner.py", "requirements.txt", "README.md"]:
        files[name] = HERE / name
    for name in ("adapter_model.safetensors", "adapter_config.json"):
        files["baseline/" + name] = BASELINE / name
    manifest = {name: digest(path) for name, path in files.items()}
    dest = out / "FinMate-Colab.zip"
    with zipfile.ZipFile(dest.with_suffix(".tmp"), "w", zipfile.ZIP_DEFLATED) as z:
        for name, path in files.items():
            z.writestr(zipfile.ZipInfo(name), path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(zipfile.ZipInfo("manifest.json"), compact(manifest))
    dest.with_suffix(".tmp").replace(dest)
    notebook = ROOT / "training/colab/FinMate_Retrain.ipynb"
    if (out / notebook.name).resolve() != notebook.resolve():
        shutil.copyfile(notebook, out / notebook.name)
    print(dest, digest(dest))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "training/dist/finmate-v2")
    parser.add_argument("--data-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(prepare(args.out), indent=2))
    if not args.data_only:
        bundle(args.out)
