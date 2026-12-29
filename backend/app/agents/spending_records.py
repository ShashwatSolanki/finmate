"""Ledger queries, receipt notes and report formatting for spending answers."""
import json
import re
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.agents.spending_intent import _CATEGORY_ALIASES
from app.db.models import ChatMessage, ChatSession, MemoryChunk, Transaction
from app.invoice.attachments import latest_invoice_metadata, looks_like_food, receipt_date
from app.invoice.schemas import StructuredInvoice, validate_invoice_totals


def recorded_cash_flow(db, user_id, start, end):
    rows = db.execute(select(
        Transaction.currency,
        func.sum(case((Transaction.amount > 0, Transaction.amount))),
        func.sum(case((Transaction.amount < 0, -Transaction.amount))),
    ).where(Transaction.user_id == user_id, Transaction.occurred_on.between(start, end))
        .group_by(Transaction.currency).order_by(Transaction.currency))
    lines = []
    for code, credits, debits in rows:
        if credits is None or debits is None:
            missing = "credits" if credits is None else "expenses"
            lines.append(f"{code} — no recorded {missing}. I need both credits and expenses to estimate savings.")
        else:
            lines.append(f"{code} {credits-debits:,.2f} net cash flow "
                         f"({credits:,.2f} in credits minus {debits:,.2f} in expenses).")
    if not lines:
        return "No recorded transactions for this period. I can't estimate savings yet."
    return "\n".join(lines) + "\nTransfers and missing entries can make cash flow differ from actual savings."


def _has_potential_duplicate_expenses(
    db: Session,
    user_id: UUID,
    start: date,
    end: date,
) -> bool:
    """Return whether any exact-match expense-debit groups need manual review."""
    normalized_category = func.lower(func.trim(func.coalesce(Transaction.category, "")))
    normalized_description = func.lower(func.trim(func.coalesce(Transaction.description, "")))
    match = db.execute(
        select(func.count(Transaction.id))
        .where(
            Transaction.user_id == user_id,
            Transaction.occurred_on >= start,
            Transaction.occurred_on <= end,
            Transaction.amount < 0,
        )
        .group_by(
            Transaction.occurred_on,
            normalized_category,
            normalized_description,
            Transaction.amount,
            Transaction.currency,
        )
        .having(func.count(Transaction.id) > 1)
        .limit(1)
    ).first()
    return match is not None


def _receipt_note(
    db: Session, user_id: UUID, request: str, start: date, end: date, *,
    food_only: bool = False, includes_all_time: bool = False,
) -> str:
    """Keep the attachment distinct from posted debits, even when their totals match."""
    if re.search(r"\b(?:only (?:recorded|saved)|(?:transactions|debits) only|ignore (?:uploads|receipts))\b", request, re.I):
        return ""
    metadata = latest_invoice_metadata(db, user_id)
    if not metadata:
        return ""
    try:
        invoice = StructuredInvoice.model_validate_json(metadata.get("invoice_payload", ""))
    except (TypeError, ValueError):
        return ""
    vendor = " ".join((invoice.vendor_name or "").split())[:100]
    if metadata.get("transaction_id"):
        if food_only and metadata.get("expense_category", "").casefold() not in _CATEGORY_ALIASES["food"]:
            return ""
        saved_date = receipt_date(metadata.get("expense_date"))
        if saved_date and not start <= saved_date <= end:
            if includes_all_time and saved_date < start:
                return f"\n\nThe receipt dated {saved_date:%d %b %Y} counts toward your all-time total only."
            return (
                f"\n\nThe latest receipt has a purchase date of {saved_date:%d %b %Y}, outside this period. "
                f"Ask about {saved_date:%B %Y} to see that expense."
            )
        return ""
    if food_only and not looks_like_food(invoice):
        return ""
    receipt = f"Your receipt from {vendor}" if vendor else "The latest receipt in this chat"
    try:
        validate_invoice_totals(invoice)
    except (ValueError, ArithmeticError):
        return f"\n\n{receipt} needs review because its amounts don't match."
    if (not invoice.total or invoice.total < 0 or metadata.get("confidence") == "low"
            or not re.fullmatch(r"[a-zA-Z]{3,8}", invoice.currency)):
        return f"\n\n{receipt} needs review before I can confirm its total."
    currency = invoice.currency.upper()
    details = f"{receipt} shows {currency} {_format_amount(invoice.total)}"
    tax = invoice.tax or sum(t.amount for t in invoice.tax_breakdown)
    if tax:
        details += f" including {currency} {_format_amount(tax)} tax"
    issued = receipt_date(invoice.invoice_date)
    if not issued:
        reason = "I couldn't verify its date, so I've kept it separate."
    elif not start <= issued <= end:
        reason = (
            f"It's dated {issued:%d %b %Y}, outside this period. "
            "If you haven't already recorded this purchase, choose “Save as expense”."
        )
    else:
        reason = (
            f"It's dated {issued:%d %b %Y}. If you paid it and haven't recorded it yet, "
            "choose “Save as expense” on the receipt."
        )
    return f"\n\n{details}. {reason}"


def _format_amount(value: Decimal) -> str:
    return f"{value:,.2f}"


def _aggregate_expenses(
    db: Session,
    user_id: UUID,
    start: date,
    end: date,
) -> dict[str, dict[str, Decimal]]:
    """Return positive expense magnitudes grouped by currency and category."""
    rows = db.execute(
        select(
            Transaction.currency,
            Transaction.category,
            func.coalesce(func.sum(-Transaction.amount), 0),
        )
        .where(
            Transaction.user_id == user_id,
            Transaction.occurred_on >= start,
            Transaction.occurred_on <= end,
            Transaction.amount < 0,
        )
        .group_by(Transaction.currency, Transaction.category)
    ).all()
    result: dict[str, dict[str, Decimal]] = {}
    for cur, category, total in rows:
        currency_code = str(cur or "INR").upper()
        display = (str(category).strip() if category else "Uncategorized")
        bucket = result.setdefault(currency_code, {})
        bucket[display] = bucket.get(display, Decimal("0")) + Decimal(str(total or 0))
    return result


def _currency_total(categories: dict[str, Decimal]) -> Decimal:
    return sum(categories.values(), start=Decimal("0"))


def _latest_csv_import_summary(db: Session, user_id: UUID) -> tuple[str, int, int] | None:
    """Read the latest persisted CSV import receipt without inferring from transaction rows."""
    if "chat_session_id" in db.info:
        # The attachment is the source of truth in chat. Free-form user messages
        # can also contain receipt-like text and must not replace a real receipt.
        receipt = db.scalar(
            select(ChatMessage.metadata_)
            .join(ChatSession)
            .where(
                ChatSession.user_id == user_id,
                ChatMessage.session_id == db.info["chat_session_id"],
                ChatMessage.role == "user",
                ChatMessage.metadata_["source"].as_string() == "transaction_csv_import",
            )
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .limit(1)
        )
        if not receipt:
            return None
        return receipt["filename"], int(receipt["imported_count"]), int(receipt["skipped_count"])

    row = db.scalars(
        select(MemoryChunk)
        .where(
            MemoryChunk.user_id == user_id,
            MemoryChunk.source == "chat",
            MemoryChunk.content.ilike("%Imported transactions CSV file:%"),
        )
        .order_by(MemoryChunk.created_at.desc(), MemoryChunk.id.desc())
        .limit(1)
    ).first()
    content = getattr(row, "content", "") if row is not None else ""
    if not isinstance(content, str) or not content:
        return None

    filename_match = re.search(
        r"(?im)^\s*(?:User:\s*)?Imported transactions CSV file:\s*(.+?)\s*$",
        content,
    )
    counts_match = re.search(
        r"(?im)^\s*Rows imported:\s*(\d+)\s*;\s*rows skipped:\s*(\d+)"
        r"(?:\s*;\s*[^.\n]+)?\s*\.?\s*$",
        content,
    )
    if not filename_match or not counts_match:
        return None
    return (
        filename_match.group(1).strip(),
        int(counts_match.group(1)),
        int(counts_match.group(2)),
    )


def _asks_about_latest_csv_import(message: str) -> bool:
    return bool(
        re.search(
            r"\b(?:latest|most recent|last)\s+csv\b",
            message,
            re.I,
        )
        or re.search(r"\bhow many\s+transactions?\s+(?:were\s+)?imported\b", message, re.I)
    )


def _count_transactions(db: Session, user_id: UUID, start: date, end: date) -> int:
    count = db.scalar(
        select(func.count(Transaction.id)).where(
            Transaction.user_id == user_id,
            Transaction.occurred_on >= start,
            Transaction.occurred_on <= end,
        )
    )
    try:
        return int(count or 0)
    except (TypeError, ValueError):
        return 0


def _potential_duplicate_rows(
    db: Session,
    user_id: UUID,
    start: date,
    end: date,
    *,
    limit: int = 8,
    category: str | tuple[str, ...] | None = None,
) -> list[str]:
    """Report exact-match transaction groups without changing or excluding records."""
    normalized_category = func.lower(func.trim(func.coalesce(Transaction.category, "")))
    normalized_description = func.lower(func.trim(func.coalesce(Transaction.description, "")))
    filters = [
        Transaction.user_id == user_id,
        Transaction.occurred_on >= start,
        Transaction.occurred_on <= end,
    ]
    if category:
        labels = (category.casefold(),) if isinstance(category, str) else category
        filters.append(normalized_category.in_(labels))
    rows = db.execute(
        select(
            Transaction.occurred_on,
            normalized_category,
            normalized_description,
            Transaction.amount,
            Transaction.currency,
            func.count(Transaction.id),
        )
        .where(*filters)
        .group_by(
            Transaction.occurred_on,
            normalized_category,
            normalized_description,
            Transaction.amount,
            Transaction.currency,
        )
        .having(func.count(Transaction.id) > 1)
        .order_by(func.count(Transaction.id).desc())
        .limit(limit)
    ).all()

    findings: list[str] = []
    for occurred_on, category, description, amount, currency_code, count in rows:
        code = str(currency_code or "INR").upper()
        value = Decimal(str(amount))
        kind = "expense debit" if value < 0 else "transaction"
        findings.append(
            f"- {occurred_on.isoformat()} | {category or 'uncategorized'} | "
            f"{description or 'no description'} | {_format_amount(abs(value))} {code} "
            f"({kind}) appears {int(count)} times."
        )
    return findings


def _duplicate_expense_summary_lines(
    db: Session,
    user_id: UUID,
    start: date,
    end: date,
    *,
    label: str,
) -> list[str]:
    """Quantify repeat-looking expense rows without deduplicating or excluding them."""
    normalized_category = func.lower(func.trim(func.coalesce(Transaction.category, "")))
    normalized_description = func.lower(func.trim(func.coalesce(Transaction.description, "")))
    rows = db.execute(
        select(
            Transaction.currency,
            Transaction.amount,
            func.count(Transaction.id),
        )
        .where(
            Transaction.user_id == user_id,
            Transaction.occurred_on >= start,
            Transaction.occurred_on <= end,
            Transaction.amount < 0,
        )
        .group_by(
            Transaction.occurred_on,
            normalized_category,
            normalized_description,
            Transaction.amount,
            Transaction.currency,
        )
        .having(func.count(Transaction.id) > 1)
    ).all()

    # [pattern count, affected rows, extra rows, one-copy value, repeated-copy value]
    by_currency: dict[str, list[Decimal | int]] = {}
    for currency_code, amount, count in rows:
        code = str(currency_code or "INR").upper()
        bucket = by_currency.setdefault(code, [0, 0, 0, Decimal("0"), Decimal("0")])
        value = abs(Decimal(str(amount)))
        copies = int(count)
        bucket[0] = int(bucket[0]) + 1
        bucket[1] = int(bucket[1]) + copies
        bucket[2] = int(bucket[2]) + copies - 1
        bucket[3] = Decimal(bucket[3]) + value
        bucket[4] = Decimal(bucket[4]) + value * (copies - 1)

    if not by_currency:
        return [f"\nDuplicate-risk summary for {label}: no exact-match repeated expense-debit groups were found."]

    lines = [
        f"\nDuplicate-risk summary for {label} (review flags, not confirmed duplicates):"
    ]
    for code in sorted(by_currency):
        patterns, affected, extras, single_copy_value, repeated_value = by_currency[code]
        lines.append(
            f"- {code}: {patterns} repeated pattern(s) affect {affected} recorded row(s); "
            f"{extras} additional matching row(s) beyond one per pattern represent "
            f"{_format_amount(Decimal(repeated_value))} {code} in repeated-copy value. "
            f"One copy per flagged pattern represents {_format_amount(Decimal(single_copy_value))} {code}. "
            "All rows remain included in totals; nothing was deleted or excluded."
        )
    return lines


def _chart(groups: dict[str, dict[str, Decimal]]) -> str:
    entries = []
    for code, rows in groups.items():
        ordered = sorted(rows.items(), key=lambda pair: -pair[1])
        entries.extend([code, category, str(amount)] for category, amount in ordered[:8])
        if len(ordered) > 8:
            rest = sum(amount for _, amount in ordered[8:])
            entries.append([code, "Remaining categories", str(rest)])
    return json.dumps(entries)


def _format_expense_groups(groups: dict[str, dict[str, Decimal]]) -> tuple[list[str], dict[str, Decimal]]:
    lines: list[str] = []
    totals: dict[str, Decimal] = {}
    if not groups:
        return ["No recorded expense debits were found for this period. This does not mean your spending was zero."], totals
    for currency_code in sorted(groups):
        categories = groups[currency_code]
        total = _currency_total(categories)
        totals[currency_code] = total
        lines.append(f"Total recorded expenses in {currency_code}: {_format_amount(total)}")
        for category, amount in sorted(categories.items(), key=lambda pair: pair[1], reverse=True):
            lines.append(f"- {category}: {_format_amount(amount)} {currency_code}")
    return lines, totals
