import io
import json
import uuid
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select

from app.agents import account_tools, budget_planner
from app.agents.budget_math import goal_gap
from app.agents.followups import resolve_spending_question
from app.agents.periods import InvalidPeriod, _expense_window
from app.api.routes import finance, jobs, transactions
from app.api.routes.chat import ChatRequest
from app.config import settings
from app.db.models import ChatMessage, ChatSession, Transaction, User
from app.generation import Job, current_job


@pytest.mark.parametrize("question,start,end", [
    ("yesterday","2024-02-29","2024-02-29"),
    ("last week","2024-02-19","2024-02-25"),
    ("prior week","2024-02-19","2024-02-25"),
    ("last 3 months","2023-12-01","2024-02-29"),
    ("Spending 11/02/2024","2024-02-11","2024-02-11"),
    ("this week","2024-02-26","2024-03-01"),
    ("past 7 days","2024-02-24","2024-03-01"),
    ("from 28/02/2024 to 1 March 2024","2024-02-28","2024-03-01"),
    ("between 2024-01-10 and 2024-01-16","2024-01-10","2024-01-16"),
    ("last year","2023-01-01","2023-12-31"),
])
def test_periods(question, start, end):
    actual = _expense_window(question, date(2024,3,1))
    assert actual[:2] == (date.fromisoformat(start),date.fromisoformat(end))


@pytest.mark.parametrize("question", ["last 0 days","on 2026-02-30","from 2025-02-13 to 2025-02-12"])
def test_invalid_period(question):
    with pytest.raises(InvalidPeriod):
        _expense_window(question, date.today())


@pytest.fixture
def workspace(api_client, monkeypatch):
    client, owner, database = api_client
    client.app.include_router(finance.router, prefix="/finance")
    client.app.include_router(transactions.router, prefix="/transactions")
    other = User(id=uuid.uuid4(), email="other@example.com", password_hash="hashed")
    with database.begin() as db:
        db.add(other)
    monkeypatch.setattr(settings, "finmate_use_rag", False)
    monkeypatch.setattr(settings, "finmate_use_llm", False)
    monkeypatch.setattr(jobs, "SessionLocal", database)
    return client, owner, other, database


def test_chat_uses_requested_window_and_follows_category(workspace):
    _, owner, _, factory = workspace
    today = date.today()
    with factory.begin() as db:
        for days, amount in [(1, 200), (16, 800)]:
            db.add(Transaction(user_id=owner.id, occurred_on=today-timedelta(days=days),
                               amount=-amount, category="Food", currency="INR"))
    session = None
    for question, amount, start in [
        ("Spending yesterday", 200, 1),
        ("Spending in the last 7 days", 200, 6),
        ("What about food?", 200, 6),
        ("And the last 30 days?", 1000, 29),
        ("What did I spend on food yesterday?", 200, 1),
        ("Pichhle 7 din mein khane pe kitna kharcha hua?", 200, 6),
    ]:
        job = Job(owner.id, ChatRequest(message=question,session_id=session))
        jobs._run(job)
        assert job.stage == "Done"
        session = job.result.session_id
        meta = job.result.metadata
        assert meta["period_start"] == (today-timedelta(days=start)).isoformat()
        assert f"{amount:,.2f}" in job.result.reply
        assert float(json.loads(meta["chart"])[0][2]) == amount
        if "food" in question.lower() or "khane" in question:
            assert meta["category"] == "food"


def test_job_stream_is_owned_and_includes_timings(workspace,monkeypatch):
    client,owner,other,_ = workspace
    client.app.include_router(jobs.router,prefix="/chat")
    job = Job(owner.id,ChatRequest(message="Spending yesterday"))
    monkeypatch.setitem(jobs.jobs,job.id,job)
    jobs._run(job)
    with pytest.raises(HTTPException):
        jobs.events(job.id,other)
    response = client.get(f"/chat/jobs/{job.id}/events")
    assert response.headers["cache-control"] == "no-store"
    frame = response.json()
    assert frame["stage"] == "Done"
    meta = frame["result"]["metadata"]
    assert int(meta["latency_ms"]) >= 0 and int(meta["queue_ms"]) >= 0 and meta["prompt_version"]


def test_verified_coaching_and_tool_selection(workspace, monkeypatch):
    client,owner,other,factory = workspace
    job = Job(owner.id,ChatRequest(message="How can I save more?"))
    client.post("/finance/plans",json=dict(kind="goal",name="Trip",currency="INR",amount="10000",monthly="750"))
    client.post("/transactions",json=dict(amount="-200",currency="INR",category="Food",occurred_on=date.today().isoformat()))
    def generate(prompt, **options):
        if options.get("selector"):
            return '["limits","goals"]'
        assert "Trip" in prompt and "4,050.00" in prompt
        assert "4,050.00" in job.draft
        return "Check the next bill before making the transfer to your savings goal.\n[Notes]\nTools needed: list_transactions"
    monkeypatch.setattr(settings,"finmate_use_llm",True)
    monkeypatch.setattr(budget_planner,"llm_available",lambda:True)
    monkeypatch.setattr(budget_planner,"generate",generate)
    with factory() as db:
        token = current_job.set(job)
        try:
            result = budget_planner.run(owner.id,job.request.message,db,"Monthly income: INR 5000")
        finally:
            current_job.reset(token)
        assert "4,050.00" in result.reply and result.metadata["source"] == "llm_with_db_context"
        assert "[Notes]" not in result.reply and "Tools needed:" not in result.reply
        assert result.metadata["selection"] == "model" and "limits" in result.metadata["tools"]
        facts,meta = account_tools.planned_context(db,other.id,"my goal","",selector=lambda *a,**k:'["delete"]')
        assert not facts and meta["tool_fallback"] and "delete" not in meta["tools"]


def test_amounts_require_evidence_in_correct_currency():
    account_tools.check_amounts("Rs. 1,50,000 and 25 dollars","1.5 lakh INR, USD 25")
    for output in ("USD 200","₹2026","₹200k","Guaranteed returns"):
        with pytest.raises(ValueError):
            account_tools.check_amounts(output,"2026-01-01, INR 200")
    question = "My emergency fund target is INR 40,000. I saved INR 15,000. What is left to save?"
    assert "INR 25,000.00" in goal_gap(question)
    assert "different currencies" in goal_gap(question.replace("INR 15","USD 15"))


def test_payment_dates_keep_original_anchor():
    due = account_tools._due
    assert due(date(2024,1,31),date(2024,2,1),"quarterly") == date(2024,4,30)
    assert due(date(2024,2,29),date(2025,1,1),"yearly") == date(2025,2,28)
    assert due(date(2024,3,1),date(2024,3,10),"weekly") == date(2024,3,15)


def test_recorded_savings_followup_and_missing_data(workspace):
    _,owner,_,factory = workspace
    with factory.begin() as db:
        for amount,code in [(900,"INR"),(-200,"INR"),(-100,"USD")]:
            db.add(Transaction(user_id=owner.id, occurred_on=date.today(),amount=amount,currency=code))
    job = Job(owner.id, ChatRequest(message="How much have I saved this month?"))
    jobs._run(job)
    assert "INR 700.00" in job.result.reply and "USD — no recorded credits" in job.result.reply
    followup = Job(owner.id, ChatRequest(message="What about last month?", session_id=job.result.session_id))
    jobs._run(followup)
    assert "can't estimate savings" in followup.result.reply
    loan = Job(owner.id, ChatRequest(message="My rent is INR 18,000. Can I afford a car loan?"))
    jobs._run(loan)
    assert "take-home" in loan.result.reply


def test_selector_can_only_emit_authorized_tools():
    class Tokenizer:
        eos_token_id = 0
        def encode(self, text, **kwargs):
            return list(text.encode())
    from array import array
    allowed = account_tools.finmate._tool_tokens(Tokenizer(), 2, True)
    sequence = array("B", b"xx")
    for char in b'["goals","worth"]':
        assert char in allowed(0,sequence)
        assert ord("x") not in allowed(0,sequence)
        sequence.append(char)
    assert allowed(0,sequence) == [0]


def test_jobs_followups_and_feedback(workspace):
    client, owner, other, factory = workspace
    message = "Is mahine khane pe kitna kharch kiya?"
    job = Job(owner.id, ChatRequest(message=message))
    jobs._run(job)
    assert job.stage == "Done" and job.result.metadata["category"] == "food"
    session = job.result.session_id
    with factory() as db:
        assert "food last week" in resolve_spending_question(db, owner.id, session, "And last week?")
        assert resolve_spending_question(db, other.id, session, "Last week?") == "Last week?"
        assert "from " in resolve_spending_question(db, owner.id, session, "And rent?")
        jobs.feedback(job.result.message_id,"up",db,owner)
        assert db.get(ChatMessage,job.result.message_id).metadata_["rating"] == "up"
        with pytest.raises(HTTPException):
            jobs.feedback(job.result.message_id,"down",db,other)
        assert finance.search("khane",db,other) == []
        assert finance.search("khane",db,owner) == [session]
    assert client.get("/finance/receipts").json() == []


def test_stopped_job_never_commits(workspace, monkeypatch):
    _, owner, other, factory = workspace
    job = Job(owner.id, ChatRequest(message="How much did I spend yesterday?"))
    monkeypatch.setitem(jobs.jobs,job.id,job)
    with pytest.raises(HTTPException):
        jobs.cancel(job.id,other)
    with pytest.raises(HTTPException):
        jobs.status(job.id,other)
    from app.api.routes import chat
    def cancel_before_commit(db):
        from app.generation import commit_reply
        assert current_job.get() is job
        jobs.cancel(job.id,owner)
        commit_reply(db)
    monkeypatch.setattr(chat,"commit_reply",cancel_before_commit)
    jobs._run(job)
    assert jobs.status(job.id,owner)["stage"]=="Stopped"
    with factory() as db:
        assert db.scalar(select(ChatMessage)) is None
        assert db.scalar(select(ChatSession)) is None


def test_linked_expense_and_library(workspace):
    client, owner, other, factory = workspace
    payload = dict(amount="-12.50", currency="INR", category="Food", occurred_on="2026-06-01")
    key = client.post("/transactions",json=payload).json()["id"]
    with factory.begin() as db:
        session = ChatSession(user_id=owner.id, title="Sample")
        db.add(session)
        db.flush()
        db.add(ChatMessage(session_id=session.id, role="user", content="Receipt",
                           metadata_={"source":"invoice_import","transaction_id":key}))
    with factory() as db:
        assert not finance.receipts(db,other)
        with pytest.raises(HTTPException):
            transactions.delete_transaction(uuid.UUID(key),db,other)
    assert client.put("/transactions/"+key,json={**payload,"amount":"90"}).status_code == 422
    assert client.put("/transactions/"+key,json={**payload,"category":"Cafe"}).status_code == 200
    assert client.get("/finance/receipts").json()[0]["metadata"]["expense_category"] == "Cafe"
    assert client.delete("/transactions/"+key).status_code == 204
    assert "transaction_id" not in client.get("/finance/receipts").json()[0]["metadata"]


def test_tools_and_plans(workspace,monkeypatch):
    client, owner, other, factory = workspace
    body = dict(kind="asset",name="Cash",currency="INR",amount="101")
    key = client.post("/finance/plans",json=body).json()["id"]
    assert client.put("/finance/plans/"+key,json={**body,"amount":"105"}).status_code==200
    client.post("/finance/plans",json={**body,"name":"Debt","kind":"liability","amount":"4"})
    with factory() as db:
        assert not finance.plans(db,other)
        with pytest.raises(HTTPException):
            finance.delete(uuid.UUID(key),db,other)
        assert "101.00" in account_tools.account_answer(db,owner.id,"Show my net worth").reply
        monkeypatch.setattr(settings,"finmate_use_llm",True)
        monkeypatch.setattr(account_tools.finmate,"llm_available",lambda: True)
        monkeypatch.setattr(account_tools.finmate,"generate",lambda *a,**k: "worth")
        result = account_tools.account_answer(db,owner.id,"My financial position?")
        assert result.metadata["selection"]=="model" and "101.00" in result.reply
        monkeypatch.setattr(account_tools.finmate,"generate",lambda *a,**k:"delete all")
        assert "clarification" in account_tools.account_answer(db,owner.id,"My financial position?").metadata["source"]
    assert client.delete("/finance/plans/"+key).status_code==204


def test_pdf_review_before_import(workspace):
    client, _, _, factory = workspace
    data = io.BytesIO()
    page = Canvas(data)
    for i,line in enumerate(["01/03/2026 Cafe 20.00 Dr","02/03/2026 Pay +123.45",
                             "03/03/2026 Ambiguous 123.00","04/03/2026 Balance -12.00 +300.00"]):
        page.drawString(30,720-24*i,line)
    page.save()
    preview = client.post("/finance/statement?currency=INR",files={"file":("test.pdf",data.getvalue(),"application/pdf")})
    assert preview.status_code==200, preview.text
    result = preview.json()
    assert result["count"] == result["skipped"] == 2
    assert "2026-03-01,Cafe,-20.00" in result["csv_text"]
    with factory() as db:
        assert db.scalar(select(Transaction)) is None
    body={"csv_text":result["csv_text"],"default_currency":"INR"}
    assert client.post("/transactions/import/csv",json=body).json()["imported_count"] == 2
    assert client.post("/transactions/import/csv",json=body).json()["imported_count"] == 0


def test_guard_rejects_unsupported_coaching_amount(workspace,monkeypatch):
    _,owner,_,factory = workspace
    monkeypatch.setattr(settings,"finmate_use_llm",True)
    monkeypatch.setattr(budget_planner,"llm_available",lambda: True)
    monkeypatch.setattr(budget_planner,"generate",lambda *a,**k:"You have INR 78,991 in savings.")
    with factory() as db:
        result = budget_planner.run(owner.id,"How can I save more?",db)
        assert result.metadata["fallback_reason"]=="ValueError"
        assert "78,991" not in result.reply


@pytest.mark.parametrize("question,generated,expected", [
    ("My income varies. How do I budget?", "Assume lowest possible expenses first.", "low-income month"),
    ("How can I reduce food delivery costs without giving up takeout?",
     "Start by streamlining order quantity.", "pickup"),
])
def test_coaching_keeps_user_constraints(workspace, monkeypatch, question, generated, expected):
    _, owner, _, factory = workspace
    monkeypatch.setattr(settings, "finmate_use_llm", True)
    monkeypatch.setattr(budget_planner, "llm_available", lambda: True)
    monkeypatch.setattr(budget_planner, "generate", lambda *a, **k: generated)
    with factory() as db:
        result = budget_planner.run(owner.id, question, db)
        assert expected in result.reply
        assert result.metadata["source"] == "db_aggregate_fallback"
