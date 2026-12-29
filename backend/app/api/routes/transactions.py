import csv
import hashlib
import io
import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.models import ChatMessage, ChatSession, MemoryChunk, Transaction, User
from app.db.session import get_db

router = APIRouter()

Currency = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3,8}$")]


class TransactionCreate(BaseModel):
    amount: Decimal = Field(..., max_digits=14, decimal_places=2, description="Negative for expense, positive for income")
    currency: Currency = "USD"
    category: str | None = Field(default=None, max_length=64, pattern=r"^[^\x00]*$")
    description: str | None = Field(default=None, pattern=r"^[^\x00]*$")
    occurred_on: date


class TransactionOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    amount: Decimal
    currency: str
    category: str | None
    description: str | None
    occurred_on: date

    model_config = {"from_attributes": True}


@router.post("", response_model=TransactionOut)
def create_transaction(
    body: TransactionCreate,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
) -> Transaction:
    row = Transaction(
        user_id=current.id,
        amount=body.amount,
        currency=body.currency,
        category=body.category,
        description=body.description,
        occurred_on=body.occurred_on,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("", response_model=list[TransactionOut])
def list_transactions(
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
) -> list[Transaction]:
    rows = db.scalars(
        select(Transaction)
        .where(Transaction.user_id == current.id)
        .order_by(Transaction.occurred_on.desc())
    ).all()
    return list(rows)


class MonthlySummary(BaseModel):
    year: int
    month: int
    currency: str
    total_expenses: Decimal


@router.get("/summary/monthly", response_model=MonthlySummary)
def monthly_summary(
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    currency: Currency | None = Query(default=None),
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
) -> MonthlySummary:
    start = date(year, month, 1)
    end = date(year + month // 12, month % 12 + 1, 1)
    filters = (
        Transaction.user_id == current.id,
        Transaction.occurred_on >= start,
        Transaction.occurred_on < end,
    )
    # Legacy transactions may have untrimmed or mixed-case currency values.
    currency_key = func.upper(func.coalesce(func.nullif(func.trim(Transaction.currency), ""), "USD"))
    if currency:
        resolved_currency = currency.strip().upper()
    else:
        currencies = db.scalars(select(currency_key).where(*filters).distinct().limit(2)).all()
        if len(currencies) > 1:
            raise HTTPException(
                status_code=422,
                detail="Transactions use multiple currencies. Specify the currency query parameter.",
            )
        resolved_currency = next(iter(currencies), "USD")

    total = db.scalar(
        select(func.coalesce(func.sum(case((Transaction.amount < 0, -Transaction.amount), else_=0)), 0)).where(
            *filters,
            currency_key == resolved_currency,
        )
    )
    return MonthlySummary(
        year=year,
        month=month,
        currency=resolved_currency,
        total_expenses=Decimal(str(total or 0)),
    )


class CsvImportBody(BaseModel):
    csv_text: str = Field(..., min_length=10, max_length=300000)
    amount_column: str = Field(default="amount")
    date_column: str = Field(default="occurred_on")
    category_column: str = Field(default="category")
    description_column: str = Field(default="description")
    currency_column: str = Field(default="currency")
    default_currency: Currency = "USD"
    max_rows: int = Field(default=2000, ge=1, le=20000)


class CsvImportOut(BaseModel):
    imported_count: int
    skipped_count: int
    duplicate_rows_skipped: int = 0
    already_imported: bool = False
    sample_errors: list[str] = Field(default_factory=list)
    imported_preview: list["CsvImportPreview"] = Field(default_factory=list)


class CsvImportPreview(BaseModel):
    amount: Decimal
    currency: str
    category: str | None = None
    description: str | None = None
    occurred_on: date


_CSV_ALIASES = {
    "amount": ("amount", "transaction amount", "value", "sum"),
    "date": ("occurred on", "date", "transaction date", "txn date", "posting date", "posted date", "date of transaction"),
    "category": ("category", "type", "expense category"),
    "description": ("description", "narration", "merchant", "particulars", "details", "transaction description"),
    "currency": ("currency", "currency code"),
    "debit": ("debit", "withdrawal", "debit amount", "withdrawal amount", "money out"),
    "credit": ("credit", "deposit", "credit amount", "deposit amount", "money in"),
}


def _normalise_header(value: str) -> str:
    return " ".join(value.strip().lower().replace("_", " ").split())


def _find_column(headers: list[str], requested: str, kind: str) -> str | None:
    indexed = {_normalise_header(h): h for h in headers}
    wanted = _normalise_header(requested)
    if wanted in indexed:
        return indexed[wanted]
    for alias in _CSV_ALIASES[kind]:
        if alias in indexed:
            return indexed[alias]
    return None


def _parse_csv_date(raw: str) -> date:
    value = raw.strip()
    try:
        return date.fromisoformat(value)
    except ValueError:
        pass
    for fmt in (
        "%Y/%m/%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y",
        "%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%d-%B-%Y", "%b %d, %Y", "%B %d, %Y",
    ):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unsupported date '{raw}' (use YYYY-MM-DD, DD/MM/YYYY, or DD-MM-YYYY)")


_CURRENCY_MARKERS = {"₹": "INR", "RS.": "INR", "RS": "INR", "$": "USD", "€": "EUR", "£": "GBP"}
_MARKER = r"Rs\.?|INR|USD|EUR|GBP|[₹$€£]"
_AMOUNT = re.compile(
    rf"(?P<sign>[+-]?)\s*(?:(?P<prefix>{_MARKER})\s*(?P<inner_sign>[+-]?))?"
    r"(?P<number>(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3}|\d+)(?:\.\d+)?|\.\d+)"
    rf"(?:\s*(?P<suffix>{_MARKER}))?",
    re.I,
)


def _csv_money(raw: str) -> tuple[Decimal, str | None]:
    """Validate the entire value before removing grouping separators."""
    value = raw.strip()
    parenthesized = value.startswith("(") and value.endswith(")")
    match = _AMOUNT.fullmatch(value[1:-1].strip() if parenthesized else value)
    if not match or (match["sign"] and match["inner_sign"]) or (match["prefix"] and match["suffix"]):
        raise ValueError(f"invalid amount '{raw[:60]}'")
    amount = Decimal(match["number"].replace(",", ""))
    if parenthesized or (match["sign"] or match["inner_sign"]) == "-":
        amount = amount.copy_negate()
    marker = (match["prefix"] or match["suffix"] or "").upper()
    return amount, _CURRENCY_MARKERS.get(marker, marker) or None


def _parse_csv_amount(raw: str) -> Decimal:
    return _csv_money(raw)[0]


def _csv_transaction(
    row: dict[str, str | None], columns: dict[str, str | None], default_currency: str,
) -> TransactionCreate:
    def cell(key: str) -> str:
        column = columns[key]
        return (row.get(column) or "").strip() if column else ""

    if None in row:
        raise ValueError("extra columns; quote values containing the CSV delimiter")
    if not cell("date"):
        raise ValueError("missing date")
    if cell("amount"):
        amount, marker = _csv_money(cell("amount"))
    else:
        debit, debit_marker = _csv_money(cell("debit") or "0")
        credit, credit_marker = _csv_money(cell("credit") or "0")
        if debit and credit:
            raise ValueError("both debit and credit are non-zero")
        if not debit and not credit:
            raise ValueError("missing amount or both debit and credit are zero")
        if debit_marker and credit_marker and debit_marker != credit_marker:
            raise ValueError("debit and credit currency markers disagree")
        amount = debit.copy_abs().copy_negate() if debit else credit.copy_abs()
        marker = debit_marker or credit_marker

    currency = cell("currency").upper() or marker or default_currency
    if marker and marker != currency:
        raise ValueError("amount currency differs from currency column")
    return TransactionCreate(
        amount=amount,
        occurred_on=_parse_csv_date(cell("date")),
        currency=currency,
        category=cell("category") or None,
        description=cell("description") or None,
    )


def _csv_import_fingerprint(body: CsvImportBody) -> str:
    """Fingerprint the file and column-mapping settings to make repeated imports idempotent."""
    parts = (
        body.csv_text.lstrip("\ufeff"),
        body.amount_column,
        body.date_column,
        body.category_column,
        body.description_column,
        body.currency_column,
        body.default_currency.upper(),
        str(body.max_rows),
    )
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()


def _transaction_import_signature(
    occurred_on: date,
    amount: Decimal,
    currency: str,
    category: str | None,
    description: str | None,
) -> tuple[date, str, Decimal, str, str]:
    """Normalized natural key used only to flag exact-match duplicate-looking rows."""
    return (
        occurred_on,
        (category or "").strip().casefold(),
        Decimal(amount).quantize(Decimal("0.01")),
        (currency or "USD").strip().upper(),
        (description or "").strip().casefold(),
    )


@router.post("/import/csv", response_model=CsvImportOut)
def import_transactions_csv(
    body: CsvImportBody,
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
) -> CsvImportOut:
    fingerprint = _csv_import_fingerprint(body)
    # Serialize overlapping imports for this user on PostgreSQL. Otherwise two
    # requests can both pass the fingerprint and existing-row checks.
    db.scalar(select(User.id).where(User.id == current.id).with_for_update())
    prior_import = db.scalar(
        select(MemoryChunk.id).where(
            MemoryChunk.user_id == current.id,
            MemoryChunk.source == "transaction_csv_import_fingerprint",
            MemoryChunk.content == fingerprint,
        )
    )
    if prior_import is not None:
        return CsvImportOut(
            imported_count=0,
            skipped_count=0,
            duplicate_rows_skipped=0,
            already_imported=True,
            sample_errors=[
                "This exact CSV content and column mapping was already imported for this account. "
                "No transactions were added again."
            ],
            imported_preview=[],
        )

    csv_text = body.csv_text.lstrip("\ufeff\r\n")
    stream = io.StringIO(csv_text, newline="")
    # Use the header so unquoted grouping commas in a bad row cannot change
    # delimiter detection for the whole file.
    try:
        delimiter = csv.Sniffer().sniff(stream.readline(), delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ","
    stream.seek(0)
    reader = csv.DictReader(stream, delimiter=delimiter, strict=True, skipinitialspace=True)
    try:
        headers = [h for h in (reader.fieldnames or []) if h.strip()]
    except csv.Error as exc:
        raise HTTPException(status_code=422, detail=f"Invalid CSV header: {exc}") from exc
    if not headers:
        return CsvImportOut(imported_count=0, skipped_count=0, sample_errors=["CSV header not found"])
    if len({_normalise_header(h) for h in headers}) != len(headers):
        raise HTTPException(status_code=422, detail="CSV column names must be unique.")
    columns = {
        "amount": _find_column(headers, body.amount_column, "amount"),
        "date": _find_column(headers, body.date_column, "date"),
        "category": _find_column(headers, body.category_column, "category"),
        "description": _find_column(headers, body.description_column, "description"),
        "currency": _find_column(headers, body.currency_column, "currency"),
        "debit": _find_column(headers, "debit", "debit"),
        "credit": _find_column(headers, "credit", "credit"),
    }
    if not columns["date"] or not any(columns[key] for key in ("amount", "debit", "credit")):
        needed = "date and amount (or debit/credit)"
        return CsvImportOut(
            imported_count=0,
            skipped_count=0,
            sample_errors=[f"Could not identify {needed} columns. Found: {', '.join(headers)}"],
        )

    # Parse first, then compare exact transaction signatures against existing rows.
    # This protects pre-fingerprint accounts when the same CSV is uploaded again.
    candidates: list[tuple[int, TransactionCreate]] = []
    skipped = 0
    errors: list[str] = []
    over_limit = 0
    try:
        for count, row in enumerate(reader, start=1):
            if count > 20000:
                raise HTTPException(status_code=422, detail="CSV exceeds 20,000 rows. Split it into smaller files.")
            if count > body.max_rows:
                over_limit += 1
                continue
            try:
                tx = _csv_transaction(row, columns, body.default_currency)
            except ValueError as exc:
                skipped += 1
                if len(errors) < 10:
                    if isinstance(exc, ValidationError):
                        issue = exc.errors()[0]
                        reason = f"{issue['loc'][0]}: {issue['msg']}"
                    else:
                        reason = str(exc)
                    errors.append(f"line {reader.line_num}: {reason}"[:300])
                continue
            candidates.append((reader.line_num, tx))
    except csv.Error as exc:
        raise HTTPException(status_code=422, detail=f"Invalid CSV near line {reader.line_num + 1}: {exc}") from exc
    if over_limit:
        skipped += over_limit
        errors.insert(0, f"Skipped {over_limit} rows beyond the import limit of {body.max_rows}.")

    existing_counts: dict[tuple[date, str, Decimal, str, str], int] = {}
    if candidates:
        earliest = min(tx.occurred_on for _, tx in candidates)
        latest = max(tx.occurred_on for _, tx in candidates)
        existing_rows = db.scalars(
            select(Transaction).where(
                Transaction.user_id == current.id,
                Transaction.occurred_on >= earliest,
                Transaction.occurred_on <= latest,
            )
        ).all()
        for row in existing_rows:
            signature = _transaction_import_signature(
                row.occurred_on,
                row.amount,
                row.currency,
                row.category,
                row.description,
            )
            existing_counts[signature] = existing_counts.get(signature, 0) + 1

    incoming_counts: dict[tuple[date, str, Decimal, str, str], int] = {}
    imported = 0
    duplicate_rows_skipped = 0
    preview: list[CsvImportPreview] = []
    for idx, tx in candidates:
        signature = _transaction_import_signature(tx.occurred_on, tx.amount, tx.currency, tx.category, tx.description)
        incoming_counts[signature] = incoming_counts.get(signature, 0) + 1
        if incoming_counts[signature] <= existing_counts.get(signature, 0):
            skipped += 1
            duplicate_rows_skipped += 1
            if len(errors) < 10:
                errors.append(
                    f"line {idx}: exact-match transaction already exists; skipped to avoid duplicate import "
                    f"({tx.occurred_on.isoformat()}, {tx.category or 'uncategorized'}, {tx.amount} {tx.currency}, "
                    f"{(tx.description or 'no description')[:80]})."
                )
            continue

        db.add(Transaction(user_id=current.id, **tx.model_dump()))
        imported += 1
        if len(preview) < 8:
            preview.append(
                CsvImportPreview(
                    amount=tx.amount.quantize(Decimal("0.01")),
                    currency=tx.currency,
                    category=tx.category,
                    description=tx.description[:500] if tx.description else None,
                    occurred_on=tx.occurred_on,
                )
            )

    # Store a durable fingerprint in the same transaction as inserted rows. A
    # repeat upload is now a no-op even when the import had no newly added rows
    # because it matched legacy transactions created before this guard existed.
    if candidates:
        db.add(
            MemoryChunk(
                user_id=current.id,
                source="transaction_csv_import_fingerprint",
                content=fingerprint,
            )
        )
    db.commit()
    return CsvImportOut(
        imported_count=imported,
        skipped_count=skipped,
        duplicate_rows_skipped=duplicate_rows_skipped,
        already_imported=False,
        sample_errors=errors[:10],
        imported_preview=preview,
    )


def _safe_csv_cell(value: object) -> str:
    """Prevent spreadsheet software from evaluating user-controlled CSV cells as formulas."""
    text_value = "" if value is None else str(value)
    if text_value.lstrip("\ufeff \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + text_value
    return text_value


@router.get("/export/csv")
def export_transactions_csv(
    db: Session = Depends(get_db),
    current: User = Depends(get_current_user),
) -> Response:
    rows = db.scalars(
        select(Transaction)
        .where(Transaction.user_id == current.id)
        .order_by(Transaction.occurred_on.desc())
    ).all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["occurred_on", "amount", "category", "description", "currency"])
    for row in rows:
        writer.writerow(
            [
                row.occurred_on.isoformat(),
                str(row.amount),
                _safe_csv_cell(row.category or ""),
                _safe_csv_cell(row.description or ""),
                _safe_csv_cell(row.currency),
            ]
        )

    return Response(
        content=output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="finmate-transactions.csv"'},
    )

def _modify(transaction_id, db, current, body=None):
    tx = db.scalar(select(Transaction).where(
        Transaction.user_id == current.id, Transaction.id == transaction_id).with_for_update())
    if tx is None:
        raise HTTPException(404, "Transaction not found.")
    linked = db.scalars(select(ChatMessage).join(ChatSession).where(
        ChatSession.user_id == current.id,
        ChatMessage.metadata_["transaction_id"].as_string() == str(transaction_id))).all()
    if body:
        if linked and body.amount >= 0:
            raise HTTPException(422, "A receipt must remain an expense.")
        for key, value in body.model_dump().items():
            setattr(tx, key, value)
    else:
        db.delete(tx)
    for message in linked:
        meta = dict(message.metadata_)
        if body:
            meta.update(expense_date=body.occurred_on.isoformat(), expense_category=body.category or "",
                        expense_amount=f"{abs(body.amount):.2f}", expense_currency=body.currency)
        else:
            for key in ("transaction_id", "expense_date", "expense_amount", "expense_category", "expense_currency"):
                meta.pop(key, None)
        message.metadata_ = meta
    db.commit()
    return tx if body else Response(status_code=204)


@router.put("/{transaction_id}", response_model=TransactionOut)
def update_transaction(transaction_id: uuid.UUID, body: TransactionCreate,
                       db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    return _modify(transaction_id, db, current, body)


@router.delete("/{transaction_id}", status_code=204)
def delete_transaction(transaction_id: uuid.UUID, db: Session = Depends(get_db),
                       current: User = Depends(get_current_user)):
    return _modify(transaction_id, db, current)
