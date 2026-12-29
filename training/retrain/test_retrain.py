"""Local checks, with a tiny random Qwen2 model for an offline training smoke test."""

import collections
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from corpus import DATA, ROOT, clean, normalize
from prepare import heldout, prepare, read, SPLITS, verify, MASS


class Dataset(unittest.TestCase):
    def test_every_row(self):
        protected, _ = heldout()
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            report = prepare(folder)
            self.assertEqual(report["audit"]["source_rows"], 28100)
            self.assertEqual(report["audit"]["hourly_totals_corrected"], 487)
            self.assertEqual(report["audit"]["duplicates_removed"], 1)
            self.assertEqual(report["audit"]["damaged_characters_repaired"], 500)
            ids, groups, prompts = {}, {}, set()
            for split in SPLITS:
                rows = read(folder / (split + ".jsonl"))
                self.assertEqual(report["splits"][split]["weight_mass"], MASS)
                self.assertTrue(any(len(r["messages"]) == 5 for r in rows))
                for row in rows:
                    verify(row)
                    self.assertGreater(row["weight"], 0)
                    self.assertEqual(groups.setdefault(row["group"], split), split)
                    self.assertNotIn(row["id"], ids)
                    ids[row["id"]] = split
                    prompt = normalize(row["messages"][1]["content"])
                    self.assertNotIn(prompt, protected)
                    self.assertNotIn(prompt, prompts)
                    prompts.add(prompt)
            lineage = read(folder / "lineage.jsonl")
            self.assertEqual([r["line"] for r in lineage], list(range(1, 28101)))
            self.assertEqual(sum(r["prior_sample"] for r in lineage), 4500)
            for item in lineage:
                self.assertEqual(ids[item["id"]], item["split"])
                if item["prior_sample"]:
                    self.assertEqual(item["split"], "train")

    def test_invoice(self):
        source = read(DATA / "finmate_train.jsonl")
        row = next(r for r in source if "51 hours at $159/hr" in r["messages"][1]["content"])
        clean_row = clean(1, row, collections.Counter())
        text = clean_row["messages"][2]["content"]
        self.assertIn("8,109.00", text)
        self.assertNotIn("8101", text)
        self.assertNotIn("Net 30", text)


class Training(unittest.TestCase):
    def test_assistant_only_and_resume(self):
        import torch
        import runner
        from transformers import Qwen2Config, Qwen2ForCausalLM, AutoTokenizer
        from peft import LoraConfig, get_peft_model, get_peft_model_state_dict
        from conversations import dialogues

        torch.set_num_threads(2)
        tok = AutoTokenizer.from_pretrained(str(ROOT / "backend/app/ml/finmate-lora"), local_files_only=True)
        messages = next(dialogues())["messages"]
        ids, labels = runner.encode(messages, tok)
        targets = [x for x in labels if x != -100]
        self.assertEqual(tok.decode(targets), "".join(m["content"] + tok.eos_token for m in messages[2::2]))
        self.assertEqual(
            ids, tok.encode(tok.apply_chat_template(messages, tokenize=False), add_special_tokens=False)
        )

        def tiny():
            torch.manual_seed(10)
            config = Qwen2Config(
                vocab_size=128,
                hidden_size=32,
                intermediate_size=64,
                num_hidden_layers=1,
                num_attention_heads=4,
                num_key_value_heads=2,
                tie_word_embeddings=True,
                eos_token_id=2,
                pad_token_id=0,
            )
            base = Qwen2ForCausalLM(config)
            return get_peft_model(
                base,
                LoraConfig(
                    r=4,
                    lora_alpha=8,
                    lora_dropout=0.05,
                    target_modules=["q_proj", "v_proj"],
                    task_type="CAUSAL_LM",
                ),
            )

        class Stub:
            pad_token_id = 0

            def save_pretrained(self, folder):
                pass

        items = [([1, i, 4, 2], [-100, -100, 4, 2], w, "BUDGET") for i, w in [(5, 0.5), (6, 1.5), (7, 1.0)]]
        config = dict(lr=0.001, batch=1, accum=2, epochs=2)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def run(model, resume=None):
                return runner.train(model, Stub(), items, items, root, config, "cpu", torch.float32, resume)

            model = tiny()
            expected = run(model)
            self.assertTrue(math.isfinite(expected))
            final = {k: v.clone() for k, v in get_peft_model_state_dict(model).items()}
            original = torch.save

            def interrupt(state, path, *args, **kw):
                original(state, path, *args, **kw)
                if isinstance(state, dict) and state.get("step") == 2:
                    raise InterruptedError

            with patch.object(torch, "save", interrupt), self.assertRaises(InterruptedError):
                run(tiny())
            checkpoint = torch.load(root / "resume.tmp", map_location="cpu", weights_only=True)
            model = tiny()
            self.assertAlmostEqual(run(model, checkpoint), expected)
            for k, v in get_peft_model_state_dict(model).items():
                torch.testing.assert_close(v, final[k], rtol=0, atol=0)


if __name__ == "__main__":
    unittest.main()
