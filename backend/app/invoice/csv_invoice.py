"""Read an item-per-row invoice or a FinMate export with a separate summary."""

import csv
import io
import re
from decimal import Decimal

from pydantic import TypeAdapter, ValidationError

from app.invoice.schemas import ParseInvoiceResult, ParsedLineItem, StructuredInvoice, TaxBreakdownItem, validate_invoice_totals

_ALIASES = {
    "item": "description",
    "invoice_no": "invoice_number",
    "vendor_name": "vendor",
    "seller": "vendor",
    "buyer": "bill_to",
    "qty": "quantity",
    "rate": "unit_price",
}
_INVOICE_FIELDS = ("invoice_number", "invoice_date", "due_date", "vendor", "bill_to", "currency")
_TOTAL_FIELDS = ("subtotal", "total", "tax", "cgst", "sgst", "igst")


def _number(row: dict[str, str], name: str, index: int) -> Decimal | None:
    raw = row.get(name)
    if not raw:
        return None
    raw = raw.removeprefix("₹").strip()
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})(?:\.\d+)?", raw):
        raise ValueError(f"Invoice CSV row {index} has an invalid {name}.")
    value = Decimal(raw.replace(",", ""))
    if value > Decimal("999999999999999") or value.as_tuple().exponent < -8:
        raise ValueError(f"Invoice CSV row {index} has an out-of-range {name}.")
    return value


def parse_invoice_csv(data: bytes, filename: str) -> ParseInvoiceResult:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    headers = ["_".join(h.strip().lower().split()) for h in reader.fieldnames or []]
    headers = [_ALIASES.get(h, h) for h in headers]
    if not {"description", "amount"}.issubset(headers):
        raise ValueError("Invoice CSV needs item or description and amount columns.")
    if len(set(headers)) != len(headers):
        raise ValueError("Duplicate invoice columns. Use one column per field.")
    reader.fieldnames = headers

    fields: dict[str, str] = {}
    totals: dict[str, Decimal] = {}
    items: list[ParsedLineItem] = []
    breakdown: list[TaxBreakdownItem] = []
    summary_seen = False
    for row in reader:
        index = reader.line_num
        if None in row:
            raise ValueError(f"Invoice CSV row {index} has extra columns. Quote amounts containing commas.")
        record = {k: (v or "").strip() for k, v in row.items()}
        if not any(record.values()):
            continue
        record["currency"] = record.get("currency", "").upper()
        # Rows in many invoice CSVs repeat the same invoice-level totals.
        # Accept matching repetitions, but never merge different invoices.
        for name in _INVOICE_FIELDS:
            value = record.get(name)
            if value and fields.setdefault(name, value) != value:
                raise ValueError(f"Conflicting {name} at row {index}. Upload one invoice at a time.")
        for name in _TOTAL_FIELDS:
            number = _number(record, name, index)
            if number is not None and totals.setdefault(name, number) != number:
                raise ValueError(f"Conflicting invoice {name} at row {index}.")
        kind = record.get("record_type", "").lower()
        if kind == "summary":
            if summary_seen or record["description"] or record["amount"]:
                raise ValueError("Expected one summary row without item details.")
            summary_seen = True
            fields["notes"] = record.get("notes", "")
            try:
                breakdown = TypeAdapter(list[TaxBreakdownItem]).validate_json(record.get("tax_breakdown") or "[]")
            except ValidationError as exc:
                raise ValueError("Invalid tax breakdown in the invoice summary.") from exc
            continue
        if kind not in {"", "line_item"}:
            raise ValueError(f"Unknown invoice record type at row {index}.")
        amount = _number(record, "amount", index)
        if not record["description"] or amount is None:
            raise ValueError(f"Invoice CSV row {index} needs both item and amount.")
        if len(items) >= 100:
            raise ValueError("An invoice can contain at most 100 line items.")
        items.append(ParsedLineItem(
            description=record["description"],
            quantity=_number(record, "quantity", index),
            unit_price=_number(record, "unit_price", index),
            amount=amount,
        ))
    if not items:
        raise ValueError("The invoice CSV has no line items.")

    gst = [TaxBreakdownItem(label=k.upper(), amount=totals[k]) for k in ("cgst", "sgst", "igst") if k in totals]
    if gst and breakdown:
        raise ValueError("Supply GST columns or a tax breakdown, not both.")
    breakdown = breakdown or gst
    tax = totals.get("tax")
    if tax is None and breakdown:
        tax = sum((part.amount for part in breakdown), Decimal(0))
    subtotal = totals.get("subtotal", sum((item.amount for item in items), Decimal(0)))
    invoice = StructuredInvoice(
        invoice_number=fields.get("invoice_number"),
        invoice_date=fields.get("invoice_date"),
        due_date=fields.get("due_date"),
        vendor_name=fields.get("vendor"),
        bill_to=fields.get("bill_to"),
        currency=fields.get("currency", "INR" if gst else "USD"),
        line_items=items,
        subtotal=subtotal,
        tax=tax,
        tax_breakdown=breakdown,
        total=totals.get("total", subtotal + (tax or Decimal(0))),
        notes=fields.get("notes") or None,
    )
    validate_invoice_totals(invoice)
    return ParseInvoiceResult(
        source_type="csv", filename=filename, confidence="high", extracted_text_preview=text[:2000], invoice=invoice,
    )
