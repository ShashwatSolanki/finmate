import json
import re
import uuid
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, case, select
from sqlalchemy.orm import Session

from app.agents.agentic_orchestrator import build_plan
from app.agents.orchestrator import run_turn
from app.agents.followups import resolve_spending_question
from app.agents.types import AgentName
from app.api.deps import get_current_user
from app.api.routes.conversations import _session_for_user, _title_from_message
from app.db.models import ChatMessage, ChatSession, MemoryChunk, User
from app.db.session import get_db
from app.generation import checkpoint, commit_reply, current_job
from app.config import settings
from app.rag.memory_store import search_memory

router = APIRouter()


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    """Force a specialist, or leave null for hybrid auto-routing."""
    agent: AgentName | None = None
    session_id: uuid.UUID | None = None

    @field_validator("message")
    @classmethod
    def require_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Please enter a message.")
        return value.strip()


class ChatResponse(BaseModel):
    message_id: uuid.UUID | None = None
    agent: str
    reply: str
    planned_steps: list[str]
    metadata: dict[str, str] = Field(default_factory=dict)
    session_id: uuid.UUID | None = None


def _normalized_tag(agent: AgentName) -> str:
    if agent == AgentName.INVOICE_GENERATOR:
        return "[AGENT: INVOICE]"
    if agent == AgentName.INVESTMENT_ANALYSER:
        return "[AGENT: INVESTMENT]"
    return "[AGENT: BUDGET]"


def _contains_raw_agent_trace(text: str) -> bool:
    """Detect tool-router/debug fragments that must never be shown as an answer."""
    return bool(
        re.search(
            r"\[\s*tokenized_tools\s*\]|\btools_needed\s*=|\btool_name\s*=|"
            r"\bAgent\s+(?:says|responds with)\b|\bAdditional tools:|\bRisk discussion:|"
            r"\bRAG chunks used\b|\bconfidence factors\b|"
            r"\bexecution path\s*(?:rules|specialist|agentic)\b|(?:^|\n)\s*tools needed\s*:",
            text or "",
            re.I,
        )
    )


def _canonical_json_tail(agent: AgentName) -> str:
    if agent == AgentName.INVOICE_GENERATOR:
        return (
            '{"intent":"create_invoice","steps":["Collect line items","Confirm totals","Generate invoice PDF"],'
            '"tools_needed":["render_invoice_pdf"],"notes":"format fallback"}'
        )
    if agent == AgentName.INVESTMENT_ANALYSER:
        return (
            '{"intent":"investment_info","steps":["Check ticker trend","Align to risk tolerance","Decide allocation"],'
            '"tools_needed":["yfinance_lookup"],"notes":"format fallback"}'
        )
    return (
        '{"intent":"budget_plan","steps":["Review expenses","Set category caps","Automate savings"],'
        '"tools_needed":["list_transactions","set_budget"],"notes":"format fallback"}'
    )


def _enforce_reply_contract(reply: str, agent: AgentName) -> str:
    """Keep machine-readable markers out of the prose without flattening its layout."""
    raw = (reply or "").replace("\r", "").strip()
    tag = _normalized_tag(agent)
    if not raw:
        return f"{tag}\n\nI can help with your request.\n\n{_canonical_json_tail(agent)}"

    # Preserve headings, portfolio rows, bullets, and paragraph breaks. Joining
    # every non-empty line with spaces turned structured financial answers into
    # one unreadable paragraph.
    if _contains_raw_agent_trace(raw):
        # Fail closed at the API boundary even if a specialist or synthesis step
        # bypasses its own output validator. Never leak tool/debug traces as advice.
        return (
            f"{tag}\n\n"
            "I couldn't produce a readable, verified answer from the agent output. "
            "No financial conclusion should be drawn from this response. Please retry the request "
            "or select the relevant specialist directly.\n\n"
            f"{_canonical_json_tail(agent)}"
        )

    paragraphs: list[str] = []
    current_lines: list[str] = []
    json_line = ""

    def flush_paragraph() -> None:
        if current_lines:
            paragraphs.append("\n".join(current_lines))
            current_lines.clear()

    for line in raw.split("\n"):
        text = line.strip()
        if not text:
            flush_paragraph()
            continue
        if text.startswith("[AGENT:") and text.endswith("]"):
            flush_paragraph()
            continue
        if text.startswith("{") and text.endswith("}"):
            try:
                json.loads(text)
            except json.JSONDecodeError:
                current_lines.append(text)
            else:
                flush_paragraph()
                json_line = text
            continue
        current_lines.append(text)

    flush_paragraph()
    prose = "\n\n".join(paragraphs).strip() or "I can help with your request."
    if not json_line:
        json_line = _canonical_json_tail(agent)
    return f"{tag}\n\n{prose}\n\n{json_line}"


def _build_recent_context(
    db: Session, user_id: uuid.UUID, turns: int = 3, *, session_id: uuid.UUID | None = None
) -> str | None:
    if turns <= 0:
        return None
    if session_id is None:
        # Standalone memory evaluation helpers operate without a chat session.
        rows = db.scalars(
            select(MemoryChunk)
            .where(MemoryChunk.user_id == user_id, MemoryChunk.source == "chat")
            .order_by(
                MemoryChunk.created_at.desc(),
                case((MemoryChunk.content.like("Assistant (%"), 0), else_=1),
                MemoryChunk.id.desc(),
            )
            .limit(turns * 2)
        ).all()
        recent = [r.content.strip() for r in rows[:turns * 2] if r.content.strip()]
    else:
        # Import endpoints write their attachment summary and message at the
        # same instant. Include those fields without re-parsing uploaded files.
        history = db.execute(
            select(ChatMessage.role, ChatMessage.agent, ChatMessage.content, MemoryChunk.content)
            .join(ChatSession, ChatSession.id == ChatMessage.session_id)
            .outerjoin(MemoryChunk, and_(
                ChatMessage.metadata_["source"].as_string().in_(("invoice_import", "transaction_csv_import")),
                MemoryChunk.user_id == user_id,
                MemoryChunk.source == "chat",
                MemoryChunk.created_at == ChatMessage.created_at,
            ))
            .where(ChatSession.user_id == user_id, ChatMessage.session_id == session_id)
            .order_by(
                ChatMessage.created_at.desc(),
                case((ChatMessage.role == "assistant", 0), else_=1),
                ChatMessage.id.desc(),
            )
            .limit(turns * 2)
        ).all()
        recent = [
            summary or (f"User: {content}" if role == "user" else f"Assistant ({agent}): {content}")
            for role, agent, content, summary in history
        ]
    # Keep the newest material when a long turn exhausts the context budget.
    chunks: list[str] = []
    remaining = 3000
    for entry in recent:
        if remaining <= 0:
            break
        chunks.append(entry[:remaining])
        remaining -= len(entry) + 1
    return "\n".join(reversed(chunks)) or None


def _latest_onboarding_context(db: Session, user_id) -> str | None:
    row = db.scalar(
        select(MemoryChunk)
        .where(MemoryChunk.user_id == user_id, MemoryChunk.source == "onboarding")
        .order_by(MemoryChunk.created_at.desc())
        .limit(1)
    )
    if not row or not row.content.strip():
        return None
    return row.content.strip()[:1200]


def _is_high_signal_user_message(text: str) -> bool:
    t = text.lower()
    has_digit = any(ch.isdigit() for ch in text)
    finance_terms = (
        "income",
        "salary",
        "rent",
        "expense",
        "spend",
        "budget",
        "save",
        "savings",
        "debt",
        "loan",
        "emi",
        "stock",
        "invest",
        "sip",
        "invoice",
        "tax",
        "category",
    )
    return has_digit or any(term in t for term in finance_terms)


def _followup_agent_override(
    db: Session, user_id: uuid.UUID, message: str, session_id: uuid.UUID | None = None
) -> AgentName | None:
    """
    Keep conversations coherent across short follow-up turns.
    If user was in investment flow, do not bounce to budget for ambiguous follow-ups.
    """
    if session_id is None:
        return None

    # Explicit multi-domain requests must reach the agentic planner instead of
    # being hijacked by conversational follow-up routing.
    if build_plan(message) is not None:
        return None

    # Do not let an earlier conversation route a new, high-signal finance
    # request to the previous specialist. Explicit requests should be freshly
    # classified; the override is reserved for short/ambiguous follow-ups.
    if _is_high_signal_user_message(message):
        return None

    t = message.strip().lower()
    if not t:
        return None

    last_agent = db.scalar(
        select(ChatMessage.agent)
        .join(ChatSession)
        .where(ChatSession.user_id == user_id, ChatMessage.session_id == session_id,
               ChatMessage.role == "assistant")
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(1)
    )
    if last_agent == AgentName.INVESTMENT_ANALYSER:
        investish = bool(
            re.search(
                r"\b(invest|investment|stock|stocks|shares|portfolio|risk|horizon|"
                r"apple|google|microsoft|aapl|msft|googl|nvda|tsla|ticker|market|sip|allocate)\b",
                t,
            )
        ) or bool(re.search(r"\$[A-Za-z]{1,5}\b", message))
        invoiceish = bool(re.search(r"\b(invoice|bill|receipt|line items|pdf)\b", t))
        if investish and not invoiceish:
            return AgentName.INVESTMENT_ANALYSER
    return None


def _should_store_assistant_reply(reply: str) -> bool:
    s = reply.strip().lower()
    if '"notes":"crisis mode"' in s or "crisis mode" in s:
        return False
    generic_markers = (
        "please share more details",
        "i need more information",
        "clarify your risk tolerance",
        "cannot provide",
    )
    return not any(m in s for m in generic_markers)


def _clean_assistant_display(reply: str) -> str:
    """Remove protocol metadata while retaining readable paragraph/list structure."""
    paragraphs: list[str] = []
    current_lines: list[str] = []

    def flush_paragraph() -> None:
        if current_lines:
            paragraphs.append("\n".join(current_lines))
            current_lines.clear()

    for line in reply.replace("\r", "").split("\n"):
        text = line.strip()
        if not text:
            flush_paragraph()
            continue
        if text.startswith("[AGENT:") and text.endswith("]"):
            flush_paragraph()
            continue
        if text.startswith("{") and text.endswith("}"):
            try:
                json.loads(text)
            except json.JSONDecodeError:
                current_lines.append(text)
            else:
                flush_paragraph()
            continue
        current_lines.append(text)

    flush_paragraph()
    return "\n\n".join(paragraphs).strip() or reply.strip()


@router.post("/message", response_model=ChatResponse)
def chat_message(
    body: ChatRequest,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
) -> ChatResponse:
    started = time.perf_counter()
    session = _session_for_user(db, current.id, body.session_id) if body.session_id else None
    # The request-scoped DB session carries the validated conversation identity
    # through multi-agent calls, including invoice/CSV attachment lookups.
    db.info["chat_session_id"] = body.session_id
    question = body.message
    if body.agent in (None, AgentName.BUDGET_PLANNER):
        question = resolve_spending_question(db, current.id, body.session_id, question)
    ctx_docs = (
        search_memory(db, current.id, body.message, k=5, min_similarity=0.22, chat_context=True)
        if settings.finmate_use_rag
        else []
    )
    recent_context = (
        _build_recent_context(db, current.id, turns=3, session_id=body.session_id)
        if body.session_id else None
    )
    onboarding_context = _latest_onboarding_context(db, current.id)
    rag = "\n---\n".join(ctx_docs) if ctx_docs else ""
    merged_context = "[User onboarding profile]\n" + onboarding_context if onboarding_context else ""
    if recent_context:
        merged_context = (merged_context + "\n\n[Recent conversation]\n" + recent_context).strip()
    if rag:
        merged_context = (merged_context + "\n\n[Retrieved memory]\n" + rag).strip()

    chosen_agent = body.agent
    if chosen_agent is None:
        chosen_agent = _followup_agent_override(db, current.id, body.message, body.session_id)

    checkpoint("Preparing answer")
    result = run_turn(
        current.id,
        question,
        db,
        agent=chosen_agent,
        rag_context=merged_context or None,
    )
    checkpoint("Verifying answer")
    result.reply = _enforce_reply_contract(result.reply, result.agent)

    meta = {str(key): str(value) for key, value in result.metadata.items()}

    # Preserve structured invoice export artifacts explicitly at the API
    # boundary. These are consumed by the UI for PDF/CSV export.
    if result.agent == AgentName.INVOICE_GENERATOR:
        for key in ("invoice_ref", "invoice_payload", "invoice_actions"):
            value = result.metadata.get(key)
            if value is not None and str(value).strip():
                meta[key] = str(value)

    if question != body.message:
        meta["resolved_question"] = question
    meta["latency_ms"] = str(round((time.perf_counter() - started) * 1000))
    job = current_job.get()
    if job:
        meta["queue_ms"] = str(job.queue_ms)
        if job.first_token_ms is not None:
            meta["first_token_ms"] = str(job.first_token_ms)
    if "llm" in meta.get("source", "") or meta.get("selection") == "model" or meta.get("fallback_reason"):
        from app.ml.finmate import model_version
        meta["model_version"] = model_version()
    meta["prompt_version"] = "finance-3"
    meta["rag_chunks_used"] = str(len(ctx_docs))
    meta["recent_turns_injected"] = str(min(3, len(re.findall(r"(?m)^User: ", recent_context or ""))))
    meta["onboarding_injected"] = "true" if onboarding_context else "false"
    if chosen_agent is not None and body.agent is None:
        meta["followup_agent_override"] = chosen_agent.value

    if session is None:
        session = ChatSession(user_id=current.id, title=_title_from_message(body.message))
        db.add(session)
        db.flush()
    # Explicit timestamps prevent PostgreSQL's transaction-stable now() default
    # from giving the user message and its reply identical timestamps.
    turn_time = datetime.now(timezone.utc)
    reply_time = turn_time + timedelta(microseconds=1)
    display_reply = _clean_assistant_display(result.reply)
    store_user = _is_high_signal_user_message(body.message)
    store_assistant = _should_store_assistant_reply(result.reply)
    # Keep the chat and memory writes in one transaction. A failed memory write
    # rolls back just the savepoint so the actual conversation can still be saved.
    try:
        with db.begin_nested():
            if store_user:
                db.add(MemoryChunk(user_id=current.id, content=f"User: {body.message[:4000]}",
                                   source="chat", created_at=turn_time))
            if store_assistant:
                db.add(MemoryChunk(user_id=current.id, source="chat", created_at=reply_time,
                                   content=f"Assistant ({result.agent.value}): {display_reply[:3500]}"))
    except Exception:
        store_user = store_assistant = False
    meta["user_memory_stored"] = str(store_user).lower()
    meta["assistant_memory_stored"] = str(store_assistant).lower()
    meta["memory_persisted"] = str(store_user or store_assistant).lower()
    db.add(
        ChatMessage(
            session_id=session.id,
            role="user",
            content=body.message,
            created_at=turn_time,
        )
    )
    message_id = uuid.uuid4()
    db.add(
        ChatMessage(
            id=message_id,
            session_id=session.id,
            role="assistant",
            content=display_reply,
            agent=result.agent.value,
            metadata_=meta,
            created_at=reply_time,
        )
    )
    if session.title == "New chat" or not session.title.strip():
        session.title = _title_from_message(body.message)
    session.updated_at = datetime.now(timezone.utc)
    commit_reply(db)

    return ChatResponse(
        message_id=message_id,
        agent=result.agent.value,
        reply=result.reply,
        planned_steps=result.planned_steps,
        metadata=dict(meta),
        session_id=session.id,
    )
