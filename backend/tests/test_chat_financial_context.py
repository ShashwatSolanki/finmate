"""Cross-check the chat endpoint and budget reports against an isolated ledger."""

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.agents import budget_planner, orchestrator
from app.agents.finance_context import extract_monthly_income
from app.agents.types import AgentName, AgentResult
from app.api.routes import chat, conversations
from app.config import settings
from app.db.models import ChatMessage, ChatSession, MemoryChunk, Transaction, User
from app.rag.memory_store import search_memory
from app.services.spending_insights import category_delta_vs_prior_month


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(settings, "finmate_use_llm", False)
    monkeypatch.setattr(settings, "finmate_use_embeddings", False)
    monkeypatch.setattr(settings, "finmate_use_rag", False)


@pytest.fixture
def ledger(database, monkeypatch):
    class TestDate(date):
        @classmethod
        def today(cls):
            return cls(2024, 3, 7)

    monkeypatch.setattr(budget_planner, "date", TestDate)
    owner = uuid4()
    with database.begin() as db:
        for day, amount, currency, category in [
            ("2024-01-31", "-75", "INR", "Food"),
            ("2024-02-01", "-15", "INR", "Food"),
            ("2024-02-29", "-10", "INR", "Food"),
            ("2024-02-29", "-100", "USD", "Rent"),
            ("2024-03-01", "-70", "INR", "Food"),
            ("2024-03-07", "-20", "INR", "Food"),
            ("2024-03-07", "10", "INR", "Food"),
            ("2024-03-08", "-600", "INR", "Food"),
        ]:
            db.add(Transaction(user_id=owner, category=category, currency=currency,
                               occurred_on=date.fromisoformat(day), amount=Decimal(amount)))
    return owner


def test_budget_coaching_without_history_can_use_configured_model(monkeypatch, database):
    calls = []
    monkeypatch.setattr(settings, "finmate_use_llm", True)
    monkeypatch.setattr(budget_planner, "llm_available", lambda: True)

    def generate(prompt, **kwargs):
        calls.append(prompt)
        return "[AGENT: BUDGET]\n\nStart by listing your fixed costs."

    monkeypatch.setattr(budget_planner, "generate", generate)
    with database() as db:
        result = budget_planner.run(uuid4(), "How can I start budgeting on an irregular income?", db)
        assert result.metadata["source"] == "llm_with_db_context"
        assert "No recorded expenses" in calls[0]
        assert "fixed costs" in result.reply
        budget_planner.run(uuid4(), "How much did I spend last month?", db)
        assert len(calls) == 1


def test_category_total_honors_calendar_month_and_leap_day(ledger, database):
    with database() as db:
        previous = budget_planner.run(ledger, "How much did I spend on food last month?", db)
        current = budget_planner.run(ledger, "How much did I spend on food this calendar month?", db)
    assert previous.metadata["period_start"] == "2024-02-01"
    assert previous.metadata["period_end"] == "2024-02-29"
    assert previous.metadata["window_days"] == "29"
    assert "INR 25.00 on Food" in previous.reply
    assert "INR 90.00 on Food" in current.reply
    assert current.metadata["window_days"] == "7"
    assert "last 30 days" not in current.reply


def test_account_total_and_month_to_date_comparison_use_all_currencies(ledger, database):
    with database() as db:
        total = budget_planner.run(ledger, "How much did I spend last month?", db)
        comparison = budget_planner.run(ledger, "Compare my spending this month to last month", db)
    assert "Total recorded expenses in INR: 25.00" in total.reply
    assert "Total recorded expenses in USD: 100.00" in total.reply
    assert comparison.metadata["newer_period_start"] == "2024-03-01"
    assert comparison.metadata["newer_period_end"] == "2024-03-07"
    assert comparison.metadata["older_period_end"] == "2024-02-29"
    assert "90.00 vs 25.00 INR" in comparison.reply


def test_signals_compare_like_currencies_separately(database):
    owner = uuid4()
    with database.begin() as db:
        for month, currency, amount in [(1, "USD", -100), (2, "USD", -50), (1, "INR", -50), (2, "INR", -100)]:
            db.add(Transaction(user_id=owner, amount=amount, occurred_on=date(2024, month, 1),
                               category="Food", currency=currency))
    with database() as db:
        signals = category_delta_vs_prior_month(db, owner, date(2024, 3, 7))
    assert "USD | Food: down about 50%" in signals
    assert "INR | Food: up about 100%" in signals


def test_direct_salary_precedes_older_profile():
    assert extract_monthly_income("My salary is GBP 4200", "Monthly income: 80000 INR") == (Decimal("4200"), "GBP")


def test_current_and_legacy_csv_receipts_are_read_without_changing_ledger(database):
    user = User(id=uuid4(), email="import@example.test")
    session = ChatSession(user_id=user.id, title="Orders")
    with database.begin() as db:
        db.add_all([user, session])
    with database() as db:
        conversations.create_transaction_csv_import(
            session.id,
            conversations.TransactionCsvImportCreate(
                filename="orders.csv", imported_count=45, skipped_count=4, duplicate_rows_skipped=2,
            ),
            db, user,
        )
        assert budget_planner._latest_csv_import_summary(db, user.id) == ("orders.csv", 45, 4)
        response = chat.chat_message(
            chat.ChatRequest(message="How many transactions were imported from the latest CSV?", session_id=session.id),
            db, user,
        )
        assert "orders.csv — 45 row(s) imported, 4 row(s) skipped" in response.reply
        assert db.query(Transaction).count() == 0
        new_chat = chat.chat_message(
            chat.ChatRequest(message="How many transactions were imported from the latest CSV?"), db, user,
        )
        assert "orders.csv" not in new_chat.reply


def test_recent_context_and_investment_followups_only_apply_in_selected_conversation(database, monkeypatch):
    user = User(id=uuid4(), email="history@example.test")
    session = ChatSession(user_id=user.id, title="Review")
    unrelated = ChatSession(user_id=user.id, title="Budget")
    with database.begin() as db:
        db.add_all([user, session, unrelated])
        db.flush()
        db.add_all([
            ChatMessage(session_id=session.id, role="user", content="Selected question"),
            ChatMessage(session_id=session.id, role="assistant", agent="investment_analyser", content="Selected answer"),
            ChatMessage(session_id=unrelated.id, role="user", content="Other question"),
            MemoryChunk(user_id=user.id, source="chat", content="Assistant (budget_planner): unrelated"),
            MemoryChunk(user_id=user.id, source="onboarding", content="Monthly income: 1500 USD"),
        ])

    observed = []

    def capture(owner, message, db, agent=None, rag_context=None):
        observed.append((agent, rag_context, db.info["chat_session_id"]))
        return AgentResult(agent=agent or AgentName.BUDGET_PLANNER, reply="Test response")

    monkeypatch.setattr(chat, "run_turn", capture)
    with database() as db:
        reply = chat.chat_message(chat.ChatRequest(message="And risk?", session_id=session.id), db, user)
        fresh = chat.chat_message(chat.ChatRequest(message="And risk?"), db, user)
    assert observed[0][0] == AgentName.INVESTMENT_ANALYSER
    assert "Selected question" in observed[0][1] and "Selected answer" in observed[0][1]
    assert "unrelated" not in observed[0][1] and "Other question" not in observed[0][1]
    assert observed[0][2] == session.id
    assert observed[1] == (None, "[User onboarding profile]\nMonthly income: 1500 USD", None)
    assert reply.metadata["recent_turns_injected"] == "1"
    assert fresh.metadata["recent_turns_injected"] == "0"


def test_chat_rejects_invalid_conversation_before_running_or_writing(database):
    user = User(id=uuid4(), email="session@example.test")
    other = ChatSession(user_id=uuid4(), title="Private")
    with database.begin() as db:
        db.add_all([user, other])
    with database() as db:
        with pytest.raises(HTTPException) as error:
            chat.chat_message(chat.ChatRequest(message="Check income", session_id=other.id), db, user)
        assert error.value.status_code == 404
        assert db.query(MemoryChunk).count() == db.query(ChatMessage).count() == 0
        assert db.query(ChatSession).count() == 1
    with pytest.raises(ValidationError):
        chat.ChatRequest(message="  \n ")


def test_chat_retrieval_excludes_obsolete_profiles_attachments_and_dedup_fingerprints(database):
    owner = uuid4()
    with database.begin() as db:
        for source, content in [
            ("chat", "User: remember my rent"),
            ("chat", "User: Uploaded invoice file: other.pdf"),
            ("chat", "User: Imported transactions CSV file: other.csv"),
            ("transaction_csv_import_fingerprint", "internal tracking value"),
            ("onboarding", "Monthly income: 50 GBP"),
        ]:
            db.add(MemoryChunk(user_id=owner, source=source, content=content))
    with database() as db:
        assert search_memory(db, owner, "Rent?", chat_context=True) == ["User: remember my rent"]


def test_orchestration_preserves_specialist_evidence_and_partial_failure_score(database, monkeypatch):
    def specialist(*args, **kwargs):
        return AgentResult(agent=AgentName.INVESTMENT_ANALYSER, reply="Measured",
                           metadata={"source": "portfolio_holdings"})

    def fail(*args, **kwargs):
        raise RuntimeError("Missing observations")

    monkeypatch.setattr(settings, "finmate_agentic_mode", True)
    monkeypatch.setattr(orchestrator.investment_analyser, "run", specialist)
    monkeypatch.setattr(orchestrator.budget_planner, "run", fail)
    with database() as db:
        single = orchestrator.run_turn(uuid4(), "Check my portfolio", db, agent=AgentName.INVESTMENT_ANALYSER)
        combined = orchestrator.run_turn(uuid4(), "Review my spending and portfolio", db)
    assert single.metadata["source"] == "portfolio_holdings"
    assert combined.metadata["plan_steps"] == "2"
    assert "execution=0.50" in combined.metadata["confidence_factors"]


@pytest.fixture
def cafe(database, monkeypatch):
    class ReportDate(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 28)

    monkeypatch.setattr(budget_planner, "date", ReportDate)
    user = User(id=uuid4(), email="cafe@example.test")
    session = ChatSession(user_id=user.id, title="Cafe")
    with database.begin() as db:
        db.add_all([user, session])
    upload = conversations.InvoiceImportCreate(
        filename="test_bill.jpg", source_type="image", confidence="medium",
        warnings=["Subtotal reconstructed from items."],
        invoice={
            "vendor_name": "The Hole in wall Cafe", "invoice_date": "28/11/25",
            "invoice_number": "73430", "currency": "INR",
            "line_items": [
                {"description": "Breakfast tacos", "amount": "300.00"},
                {"description": "French toast", "amount": "190.00"},
                {"description": "Breakfast bake", "amount": "210.00"},
                {"description": "Pancakes", "amount": "280.00"},
            ],
            "subtotal": "980.00", "tax": "49.00", "total": "1029.00",
            "tax_breakdown": [{"label": label, "amount": "24.50"} for label in ("CGST", "SGST")],
        },
    )
    with database() as db:
        saved = conversations.create_invoice_import(session.id, upload, db, user)
    return user, session.id, saved


def test_spending_questions_explain_older_receipt_in_same_chat_only(database, cafe):
    user, session_id, saved = cafe
    assert saved.metadata["suggested_category"] == "Food"
    assert saved.metadata["suggested_date"] == "2025-11-28"
    with database() as db:
        for prompt in ("how much have i spent on foods recently", "how much have i spent in total"):
            response = chat.chat_message(chat.ChatRequest(message=prompt, session_id=session_id), db, user)
            assert response.agent == AgentName.BUDGET_PLANNER
            assert "last 30 days" in response.reply
            assert "The Hole in wall Cafe" in response.reply
            assert "INR 1,029.00 including INR 49.00 tax" in response.reply
            assert "28 Nov 2025, outside this period" in response.reply
            assert "single spending category" not in response.reply
            assert "Duplicate-risk" not in response.reply
        assert db.query(Transaction).count() == 0
        other = chat.chat_message(chat.ChatRequest(message=prompt), db, user)
        assert "Cafe" not in other.reply
        db.info["chat_session_id"] = session_id
        assert "Cafe" not in budget_planner.run(uuid4(), prompt, db).reply
        assert "Cafe" not in budget_planner.run(user.id, "How much did I spend on rent?", db).reply


@pytest.mark.parametrize("issued, expected", [
    ("2026-12-15", "Save as expense"), ("unclear", "couldn't verify its date"),
])
def test_unsaved_receipt_and_food_groups_remain_separate(database, cafe, issued, expected):
    user, session_id, saved = cafe
    with database() as db:
        attachment = db.get(ChatMessage, saved.id)
        original = attachment.metadata_["invoice_payload"]
        attachment.metadata_ = {**attachment.metadata_, "invoice_payload": original.replace("28/11/25", issued)}
        for category, amount in [("Food", -100), ("Groceries", -20), ("Dining", -5), ("Rent", -99), ("Food", 3)]:
            db.add(Transaction(user_id=user.id, category=category, amount=amount, currency="INR",
                               occurred_on=date(2026, 12, 15)))
        db.commit()
        db.info["chat_session_id"] = session_id
        for term in ("food", "foods"):
            answer = budget_planner.run(user.id, f"How much have I spent on {term} recently?", db)
            assert "INR 125.00 on Food" in answer.reply
            assert "INR 1,029.00" in answer.reply
            assert expected in answer.reply
        total = budget_planner.run(user.id, "How much have I spent in total?", db)
        assert "INR 224.00" in total.reply
        assert "INR 1,029.00" in total.reply
        assert db.query(Transaction).count() == 5


def test_confirmed_expense_saved_once_and_only_by_its_owner(database, cafe):
    user, session_id, saved = cafe
    body = conversations.ReceiptExpense(
        amount="1029.00", currency="INR", category="Food", occurred_on=date(2026, 12, 5),
    )
    with database() as db:
        other = User(id=uuid4(), email="other@example.test")
        with pytest.raises(HTTPException) as exc:
            conversations.save_receipt_expense(session_id, saved.id, body, db, other)
        assert exc.value.status_code == 404
        first = conversations.save_receipt_expense(session_id, saved.id, body, db, user)
        retry = conversations.save_receipt_expense(session_id, saved.id, body, db, user)
        transaction = db.query(Transaction).one()
        assert transaction.amount == Decimal("-1029.00")
        assert first.metadata["transaction_id"] == retry.metadata["transaction_id"] == str(transaction.id)
        assert first.metadata["expense_date"] == "2026-12-05"
        assert conversations.list_messages(session_id, db, user)[0].metadata == first.metadata
        db.info["chat_session_id"] = session_id
        answer = budget_planner.run(user.id, "how much have i spent on foods recently", db)
        assert "INR 1,029.00 on Food" in answer.reply
        assert answer.reply.count("1,029.00") == 1
        assert "2025" not in answer.reply


def test_matching_bank_entry_requires_separate_confirmation(database, cafe):
    user, session_id, saved = cafe
    body = conversations.ReceiptExpense(
        amount="1029.00", currency="INR", category="Food", occurred_on=date(2025, 11, 28),
    )
    with database() as db:
        db.add(Transaction(user_id=user.id, amount=-1029, currency="INR", occurred_on=body.occurred_on))
        db.commit()
        with pytest.raises(HTTPException) as exc:
            conversations.save_receipt_expense(session_id, saved.id, body, db, user)
        assert exc.value.status_code == 409
        assert db.query(Transaction).count() == 1
        body.confirm_duplicate = True
        conversations.save_receipt_expense(session_id, saved.id, body, db, user)
        assert db.query(Transaction).count() == 2
        db.info["chat_session_id"] = session_id
        answer = budget_planner.run(user.id, "how much have i spent in total", db)
        assert "28 Nov 2025 counts toward your all-time total only" in answer.reply


def test_food_and_account_totals_for_named_month_after_confirmation(database, cafe):
    user, session_id, saved = cafe
    body = conversations.ReceiptExpense(
        amount="1029.00", currency="INR", category="Food", occurred_on=date(2025, 11, 28),
    )
    with database() as db:
        conversations.save_receipt_expense(session_id, saved.id, body, db, user)
        for prompt in ("How much did I spend on food in November 2025?", "How much did I spend for Nov 2025?"):
            response = chat.chat_message(chat.ChatRequest(message=prompt, session_id=session_id), db, user)
            assert response.metadata["period_start"] == "2025-11-01"
            assert response.metadata["period_end"] == "2025-11-30"
            assert "November 2025" in response.reply
            assert response.reply.count("INR 1,029.00") == 1
            assert "outside this period" not in response.reply
        overall = chat.chat_message(chat.ChatRequest(message="how much have i spent in total", session_id=session_id), db, user)
        assert "all-time recorded spending totals INR 1,029.00" in overall.reply
        assert "no saved expenses in the last 30 days" in overall.reply
        explicit = budget_planner.run(user.id, "How much have I spent on food for all time?", db)
        assert "INR 1,029.00 on Food" in explicit.reply
        assert "outside this period" not in explicit.reply


def test_total_includes_older_debits_but_keeps_currencies_and_time_ranges_separate(database, ledger):
    with database() as db:
        total = budget_planner.run(ledger, "How much have I spent in total?", db)
        assert "all-time recorded spending totals INR 190.00, USD 100.00" in total.reply
        assert "Total recorded expenses in INR: 100.00" in total.reply
        assert "Total recorded expenses in USD: 100.00" in total.reply
        assert total.metadata["also_includes_all_time"] == "true"
        recent = budget_planner.run(ledger, "How much have I spent recently in total?", db)
        assert "190.00" not in recent.reply
        assert "all-time" not in recent.reply


def test_unrelated_or_unreconciled_receipts_cannot_supply_food_amounts(database, cafe):
    user, session_id, saved = cafe
    with database() as db:
        db.info["chat_session_id"] = session_id
        attachment = db.get(ChatMessage, saved.id)
        original = attachment.metadata_["invoice_payload"]
        for payload in (
            original.replace("1029.00", "9000.00"),
            original.replace("Cafe", "Tech").replace("Breakfast", "Laptop").replace("Pancakes", "Keyboard"),
        ):
            attachment.metadata_ = {**attachment.metadata_, "invoice_payload": payload}
            db.flush()
            result = budget_planner.run(user.id, "How much have I spent on foods recently?", db)
            assert "1,029.00" not in result.reply
            assert "9,000.00" not in result.reply


@pytest.mark.parametrize("question", [
    "How much should I save each month if my income varies?",
    "Compare two budgeting methods for a freelancer.",
    "How can I balance my rent and savings goals?",
])
def test_coaching_reaches_model_with_latest_context(database, monkeypatch, question):
    calls = []

    def generate(prompt, **kwargs):
        calls.append((prompt, kwargs))
        return "[AGENT: BUDGET]\nUse your lowest typical income month to plan your essential bills."

    monkeypatch.setattr(settings, "finmate_use_llm", True)
    monkeypatch.setattr(budget_planner, "llm_available", lambda: True)
    monkeypatch.setattr(budget_planner, "generate", generate)
    history = "[User onboarding profile]\nMonthly income: 40000 INR\n\n[Recent conversation]\n"
    history += "x" * 2400 + "\nUser: My rent is fixed.\n\n[Retrieved memory]\nUnrelated old summary"
    with database() as db:
        answer = budget_planner.run(uuid4(), question, db, rag_context=history)
    assert answer.metadata["source"] == "llm_with_db_context"
    prompt, options = calls[0]
    assert ("My rent is fixed" in prompt) == ("rent" in question)
    assert ("40000 INR" in prompt) == ("varies" not in question)
    assert "Unrelated old summary" not in prompt
    assert prompt.endswith(question) and options["current_request"] == question


def test_multicurrency_coaching_stays_on_topic_and_keeps_figures_separate(database, ledger, monkeypatch):
    prompts = []
    monkeypatch.setattr(settings, "finmate_use_llm", True)
    monkeypatch.setattr(budget_planner, "llm_available", lambda: True)

    def generate(prompt, **kwargs):
        prompts.append(prompt)
        return "[AGENT: BUDGET]\nPlan one takeout night ahead and compare delivery fees with pickup."

    monkeypatch.setattr(budget_planner, "generate", generate)
    with database() as db:
        answer = budget_planner.run(ledger, "How can I cut food delivery costs without giving up takeout?", db)
        assert "takeout night" in answer.reply
        assert "Total recorded expenses in INR: 100.00" in prompts[0]
        assert "Total recorded expenses in USD: 100.00" in prompts[0]
        summary = budget_planner.run(ledger, "Summarize my spending by category this month.", db)
        assert "Food: 90.00 INR" in summary.reply
        assert "Data completeness" not in summary.reply
        assert "Duplicate-risk summary" not in summary.reply
        assert len(prompts) == 1


@pytest.mark.parametrize("malformed", [
    '[AGENT: BUDGET]\n{"intent":"budget_plan","steps":[]}',
    '[AGENT: INVOICE]\nHere is your invoice.',
    '',
])
def test_incomplete_model_answers_have_a_relevant_fallback(database, monkeypatch, malformed):
    monkeypatch.setattr(settings, "finmate_use_llm", True)
    monkeypatch.setattr(budget_planner, "llm_available", lambda: True)
    monkeypatch.setattr(budget_planner, "generate", lambda *args, **kwargs: malformed)
    with database() as db:
        answer = budget_planner.run(uuid4(), "How can I cut my food delivery expenses?", db)
    assert answer.metadata["source"] == "db_aggregate_fallback"
    assert "delivery" in answer.reply
    assert "invoice" not in answer.reply
    assert "50/30/20" not in answer.reply


def test_new_question_drops_unrelated_history_but_followup_retains_it():
    history = "[Recent conversation]\nUser: My delivery costs increased by 100%\nAssistant (budget_planner): Compare fees."
    assert "delivery" not in budget_planner._coaching_context("How much should I save if my income varies?", history)
    assert "delivery" in budget_planner._coaching_context("What can I do about that?", history)
    assert "delivery" in budget_planner._coaching_context("How can I cut delivery costs?", history)
