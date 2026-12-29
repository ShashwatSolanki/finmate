"""Interpret short follow-ups only against the most recent turn in this conversation."""
import re

from sqlalchemy import select

from app.agents.periods import is_period, _DATE
from app.db.models import ChatMessage, ChatSession


def resolve_spending_question(db, user_id, session_id, message):
    text = message.lower().strip(" .?!")
    for phrase, replacement in (
        ("pichle mahine", "last month"), ("pichhle mahine", "last month"),
        ("is mahine", "this month"), ("aaj", "today"), ("kal", "yesterday"),
        ("khane", "food"), ("khaane", "food"), ("khana", "food"),
        ("kiraye", "rent"), ("kiraya", "rent"),
    ):
        text = re.sub(rf"\b{phrase}\b", replacement, text)
    if re.search(r"\bkitn[ae]\b", text) and re.search(r"\b(?:kharch[a]?|spend|kiya|lag[ae])\b", text):
        categories = re.findall(r"\b(?:food|rent|shopping|travel|fuel|transport|groceries)\b", text)
        period = re.search(r"\b(?:today|yesterday|(?:this|last) (?:month|week))\b", text)
        if categories:
            return "How much did I spend on " + " and ".join(categories) + (" " + period[0] if period else "")
        if not re.search(r"\b(?:pe|par|mein)\b", text):
            return "How much did I spend " + (period[0] if period else "in total")
    if not session_id or len(text) > 110:
        return message
    short = re.sub(r"^(?:and |what about |how about |aur |for |show me )", "", text).strip()
    if not is_period(short) and not re.fullmatch(
        r"(?:food|foods|groceries|rent|shopping|transport|fuel|utilities|dining|healthcare|entertainment|by category|break it down|in total)", short
    ):
        return message
    row = db.scalar(select(ChatMessage).join(ChatSession).where(
        ChatSession.user_id == user_id, ChatMessage.session_id == session_id
    ).order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc()).limit(1))
    if not row or row.role != "assistant":
        return message
    meta = row.metadata_ or {}
    if meta.get("source") not in {"transaction_aggregate", "transaction_aggregate_no_match", "deterministic_spending_report"}:
        return message
    if is_period(short):
        category = meta.get("category")
        if re.fullmatch(_DATE, short, re.I):
            short = "on " + short
        if category:
            return f"How much did I spend on {category} {short}?"
        return f"Summarize my spending by category {short}." if meta.get("breakdown") else f"How much did I spend {short}?"
    if not meta.get("period_start") or not meta.get("period_end"):
        return message
    span = f"from {meta['period_start']} to {meta['period_end']}"
    if short in ("by category", "break it down"):
        return f"Summarize my spending by category {span}"
    return f"How much did I spend {'in total' if short == 'in total' else 'on ' + short} {span}"
