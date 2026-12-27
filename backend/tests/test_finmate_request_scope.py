"""Do not let injected context silently replace a model reply with a crisis template."""

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
import time

import pytest

from app.ml import finmate
from app.ml.cache import legacy_cache_dir


@pytest.mark.parametrize("question", [
    "My groceries increased by 100%. What can I change?",
    "I broke down my budget into categories.",
    "Should I put all my money into one account?",
    "How can I cut my delivery bills?",
])
def test_only_current_distress_can_bypass_generation(monkeypatch, question):
    class ModelRequested(Exception):
        pass

    def load():
        raise ModelRequested

    monkeypatch.setattr(finmate, "_load_model", load)
    with pytest.raises(ModelRequested):
        finmate.generate(f"Earlier: I lost my job\n\n{question}", current_request=question)


def test_real_rent_emergency_still_gets_immediate_help():
    assert "crisis mode" in finmate.generate("I can't pay my rent this week.")


def test_explicit_hub_cache_takes_priority_over_legacy_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("TRANSFORMERS_CACHE", str(tmp_path))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    name = "Qwen/sample"
    assert legacy_cache_dir(name) is None
    refs = tmp_path / "models--Qwen--sample" / "refs"
    refs.mkdir(parents=True)
    (refs / "main").write_text("cached")
    assert legacy_cache_dir(name) == str(tmp_path)
    monkeypatch.setenv("HF_HUB_CACHE", "explicit")
    assert legacy_cache_dir(name) is None


def test_bundled_weights_resolve_independently_of_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(finmate.settings, "finmate_lora_path", "app/ml/finmate-lora")
    assert finmate._resolve_lora_root() == Path(finmate.__file__).parent / "finmate-lora"


def test_simultaneous_new_chats_load_only_one_model(monkeypatch):
    calls = []

    @lru_cache(maxsize=1)
    def load():
        calls.append(1)
        time.sleep(0.03)
        return object()

    monkeypatch.setattr(finmate, "_cached_model", load)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [pool.submit(finmate._load_model) for _ in range(2)]
        assert first.result() is second.result()
    assert len(calls) == 1
