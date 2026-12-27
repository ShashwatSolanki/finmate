"""Do not let injected context silently replace a model reply with a crisis template."""

import pytest

from app.ml import finmate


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
