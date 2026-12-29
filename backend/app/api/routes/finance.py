import csv
import io
import re
import uuid
from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.routes.conversations import MessageOut
from app.api.routes.invoices import _read_upload_limited
from app.api.routes.transactions import Currency, _csv_transaction, _find_column
from app.db.models import ChatMessage, ChatSession, Plan, User
from app.db.session import get_db

router = APIRouter()


class PlanInput(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00]+$")
    kind: Literal["goal", "bill", "asset", "liability"]
    currency: Currency
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    saved: Decimal = Field(default=Decimal(0), ge=0, max_digits=14, decimal_places=2)
    monthly: Decimal = Field(default=Decimal(0), ge=0, max_digits=14, decimal_places=2)
    due_date: date | None = None
    cadence: Literal["weekly", "monthly", "quarterly", "yearly"] = "monthly"

    @model_validator(mode="after")
    def validate_plan(self):
        self.name = self.name.strip()
        if not self.name or (self.kind == "bill" and not self.due_date):
            raise ValueError("Enter a name and a first due date for recurring bills.")
        if self.kind != "bill" and self.cadence != "monthly":
            raise ValueError("Only bills can have a payment schedule.")
        if self.kind != "goal" and (self.saved or self.monthly):
            raise ValueError("Savings apply only to goals.")
        return self


class PlanOutput(PlanInput):
    id: uuid.UUID
    model_config = {"from_attributes": True}


@router.get("/plans", response_model=list[PlanOutput])
def plans(db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    return db.scalars(select(Plan).where(Plan.user_id == current.id).order_by(Plan.name)).all()


@router.post("/plans", response_model=PlanOutput, status_code=201)
def create(body: PlanInput, db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    row = Plan(user_id=current.id, **body.model_dump())
    db.add(row)
    db.commit()
    return row


def _owned(db, owner, key):
    row = db.scalar(select(Plan).where(Plan.id == key, Plan.user_id == owner))
    if row is None:
        raise HTTPException(404, "Plan not found.")
    return row


@router.put("/plans/{key}", response_model=PlanOutput)
def update(key: uuid.UUID, body: PlanInput, db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    row = _owned(db, current.id, key)
    for attr, value in body.model_dump().items():
        setattr(row, attr, value)
    db.commit()
    return row


@router.delete("/plans/{key}", status_code=204)
def delete(key: uuid.UUID, db: Session = Depends(get_db), current: User = Depends(get_current_user)) -> None:
    db.delete(_owned(db, current.id, key))
    db.commit()


@router.get("/receipts")
def receipts(db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    rows = db.scalars(select(ChatMessage).join(ChatSession).where(
        ChatSession.user_id == current.id, ChatMessage.metadata_["source"].as_string() == "invoice_import"
    ).order_by(ChatMessage.created_at.desc()))
    return [dict(session_id=row.session_id, **MessageOut.from_row(row).model_dump()) for row in rows]


@router.get("/search")
def search(q: str, db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    if not 2 <= len(q.strip()) <= 150:
        return []
    return db.scalars(select(ChatMessage.session_id).join(ChatSession).where(
        ChatSession.user_id == current.id, ChatMessage.content.icontains(q.strip(), autoescape=True)
    ).distinct()).all()


def _direction(value):
    # A bare unsigned amount could be either debit or credit.
    match = re.fullmatch(r"([+-]?)([\d,]+(?:\.\d{1,2})?)\s*(dr|cr)?", value.strip(), re.I)
    if not match:
        raise ValueError
    sign, amount, suffix = match.groups()
    direction = {"dr": "-", "cr": "+"}.get((suffix or "").lower())
    if (not sign and not direction) or (direction and sign and direction != sign):
        raise ValueError
    return (sign or direction) + amount


def preview_pdf(data: bytes, currency: str):
    import pdfplumber
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["date", "description", "amount", "currency", "category"])
    skipped = count = 0

    def append(row, columns):
        nonlocal count, skipped
        try:
            if columns.get("amount") and row.get(columns["amount"]):
                row[columns["amount"]] = _direction(row[columns["amount"]])
            item = _csv_transaction(row, columns, currency)
            if not item.amount:
                raise ValueError
        except (ValueError, ArithmeticError):
            skipped += 1
            return
        writer.writerow([item.occurred_on, item.description, item.amount, item.currency, item.category])
        count += 1
        if count > 2000 or stream.tell() > 300000:
            raise HTTPException(422, "Split the statement into smaller PDFs.")

    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if len(pdf.pages) > 40:
            raise HTTPException(422, "Please upload up to 40 pages at a time.")
        for page in pdf.pages:
            recognized = False
            for table in page.extract_tables():
                if not table:
                    continue
                headers = [" ".join((cell or "").split()) for cell in table[0]]
                columns = {key: _find_column(headers, key, key)
                           for key in ("date", "amount", "description", "debit", "credit", "currency", "category")}
                if not columns["date"] or not any(columns[k] for k in ("amount", "credit", "debit")):
                    continue
                recognized = True
                fields = [h.casefold() for h in headers if h]
                if len(fields) != len(set(fields)):
                    skipped += len(table) - 1
                    continue
                for cells in table[1:]:
                    append(dict(zip(headers, [(c or "").strip() for c in cells])), columns)
            if recognized:
                continue
            for line in (page.extract_text() or "").splitlines():
                match = re.match(r"^(\d{1,4}[/-]\d{1,2}[/-]\d{1,4})\s+(.+?)\s+([+-]?[\d,]+(?:\.\d{1,2})?\s*(?:dr|cr)?)$", line, re.I)
                # Never take a trailing balance from a multi-amount row.
                if not match or re.search(r"(?:^|\s)[+-]?[\d,]+(?:\.\d+)?(?:\s|$)|\b(?:dr|cr|balance)\b", match[2], re.I):
                    skipped += int(bool(re.match(r"^\d+[/-]", line)))
                    continue
                keys = ("date", "description", "amount")
                append(dict(zip(keys, match.groups())), {"currency": None, "category": None, **{k: k for k in keys}})
    if not count:
        raise HTTPException(422, "No unambiguous rows found. Try a bank CSV or a text PDF with debit and credit columns.")
    return {"csv_text": stream.getvalue(), "count": count, "skipped": skipped}


@router.post("/statement")
async def statement(file: UploadFile, currency: Currency, current: User = Depends(get_current_user)):
    data = await _read_upload_limited(file)
    if not data.startswith(b"%PDF"):
        raise HTTPException(422, "Choose a statement PDF.")
    try:
        return await run_in_threadpool(preview_pdf, data, currency.upper())
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "Could not read the statement. Try an unlocked text PDF or CSV.") from None
