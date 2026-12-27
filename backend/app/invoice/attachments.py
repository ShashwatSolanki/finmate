"""Read structured uploads from the active conversation, never from semantic memory."""

import re
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ChatMessage, ChatSession
from app.invoice.schemas import StructuredInvoice


def latest_invoice_metadata(db: Session, user_id: UUID) -> dict | None:
    session_id = db.info.get("chat_session_id")
    if not isinstance(session_id, UUID):
        return None
    return db.scalar(
        select(ChatMessage.metadata_)
        .join(ChatSession)
        .where(
            ChatSession.user_id == user_id,
            ChatSession.id == session_id,
            ChatMessage.role == "user",
            ChatMessage.metadata_["source"].as_string() == "invoice_import",
        )
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(1)
    )


def receipt_date(raw: str | None) -> date | None:
    value = (raw or "").strip().replace("-", "/").replace(".", "/")
    for fmt in ("%Y/%m/%d", "%d/%m/%Y", "%d/%m/%y", "%d %b %Y", "%d %B %Y", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def looks_like_food(invoice: StructuredInvoice) -> bool:
    """Suggest a category for review, never automatically create a transaction."""
    text = " ".join([invoice.vendor_name or "", *(item.description for item in invoice.line_items)])
    return bool(re.search(
        r"\b(?:caf[eé]|restaurant|bakery|diner|bistro|pizzeria|groceries|breakfast|pizza|pancakes|biryani)\b",
        text, re.I,
    ))
