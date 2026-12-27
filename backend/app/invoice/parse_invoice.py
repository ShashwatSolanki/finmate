"""Parse structured invoice fields from extracted OCR/PDF text."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation

from app.invoice.schemas import ParsedLineItem, ParseInvoiceResult, StructuredInvoice, TaxBreakdownItem

_CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR", "¥": "JPY"}
_CURRENCY_CODE = re.compile(r"\b(USD|EUR|GBP|INR|JPY|CAD|AUD|CHF|SGD)\b", re.I)

_INV_NUM = re.compile(
    r"\b(?:invoice|bill)\b[ \t]*(?:(?:#|no\b\.?|number\b)[: \t;,.]*(?:\n[ \t]*)?|"
    r"[: \t]+(?=[A-Z0-9\-_/]*\d))(?!invoice\b|date\b|due\b)([A-Z0-9][A-Z0-9\-_/]{2,24})",
    re.I,
)
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_DATE = re.compile(
    r"\b(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|"
    rf"{_MONTH}\s+\d{{1,2}},?\s+\d{{4}}|\d{{1,2}}\s+{_MONTH}\s+\d{{4}})\b",
    re.I,
)
_VENDOR = re.compile(r"(?:from|vendor|seller|supplier)[:\s]+(.{2,80})", re.I)
_BILL_TO = re.compile(
    r"\b(?:bill\s*to|billed\s*to|customer)\b[: \t]*(?:\n[ \t]*)?"
    r"(?![ \t]*(?:payment\s+method|place\s+of\s+supply|\|))([^\n|]{2,120})",
    re.I,
)

# Recognized currency markers that can prefix an amount, e.g. "Rs. 799.00", "$1,234.56", "INR 498.00".
# "Rs[.,]?" tolerates OCR misreading the period in "Rs." as a comma ("Rs,"), which happens often
# enough with small/antialiased screenshot text to be worth handling explicitly.
_CURRENCY_PREFIX = r"(?:Rs[.,]?|INR|USD|EUR|GBP|[\$€£₹])"
_MONEY = rf"(?:{_CURRENCY_PREFIX}\s*)?\d[\d,]*[.,]\d{{2}}"

# description ... amount  OR  amount description  OR  qty x unit = total
_LINE_DESC_AMT = re.compile(rf"^(.{{1,500}}?)\s+({_MONEY})$", re.I)
_LINE_AMT_DESC = re.compile(rf"^({_MONEY})\s+(.{{1,500}}?)$", re.I)
_LINE_QTY = re.compile(
    rf"^(.{{1,500}}?)\s+(\d+(?:\.\d+)?)\s*[x×]\s*({_MONEY})\s*=\s*({_MONEY})$",
    re.I,
)

_TOTAL = re.compile(
    rf"^(?:grand\s*)?total\s*(?:\([^)]*\))?\s*:?\s*({_MONEY})",
    re.I | re.M,
)
_SUBTOTAL = re.compile(
    rf"sub\s*total\s*(?:\([^)]*\))?\s*:?\s*{_CURRENCY_PREFIX}?\s*([\d,]+[.,]\d{{2}})",
    re.I,
)
_TAX_LINE = re.compile(
    rf"^(?P<label>(?:CGST|SGST|IGST|GST|VAT|(?:Total\s+)?Tax)"
    rf"(?:\s*\(?\d+(?:\.\d+)?\s*%\)?)?)\s*:?\s*(?P<amount>{_MONEY})$",
    re.I,
)

_SKIP_LINE = re.compile(
    r"^(invoice|bill\s*to|ship\s*to|description|qty|quantity|amount|unit\s*price|sub\s*total|grand\s*total|total|tax|vat|(?:c|s|i)?gst|notes?|payment)\b",
    re.I,
)

# Receipt/OCR table rows with a quantity, unit price, and line amount.
_RECEIPT_ITEM_ROW = re.compile(
    rf"^(?P<description>.{{1,500}}?)\s+(?P<quantity>\d+(?:\.\d+)?)\s+"
    rf"(?P<unit_price>{_MONEY})\s+(?P<amount>{_MONEY})$",
    re.I,
)


def _has_table_header(line: str) -> bool:
    return bool(
        re.search(r"\b(?:item|description)\b", line, re.I)
        and re.search(r"\b(?:qty|quantity)\b", line, re.I)
        and re.search(r"\b(?:price|amount)\b", line, re.I)
    )


def _to_decimal(raw: str) -> Decimal | None:
    """Convert a numeric/currency string like 'Rs. 2,499.00' or '$1,234.56' to Decimal.

    Strips known currency words/symbols and thousands separators first, since a naive
    ``replace(",", "")`` leaves prefixes like "Rs." in place and breaks Decimal parsing.
    """
    cleaned = re.sub(r"(?i)rs[.,]?|inr|usd|eur|gbp|chf|cad|aud|sgd|[\$€£₹¥\s]", "", raw).strip()
    # OCR often reads the decimal point as a comma ("190,00"). Distinguish
    # that form from thousands separators ("1,900.00") before Decimal parsing.
    if "." in cleaned:
        cleaned = cleaned.replace(",", "")
    elif re.search(r",\d{2}$", cleaned):
        whole, fractional = cleaned.rsplit(",", 1)
        cleaned = whole.replace(",", "") + "." + fractional
    else:
        cleaned = cleaned.replace(",", "")
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


def _detect_currency(text: str) -> str:
    for sym, code in _CURRENCY_SYMBOLS.items():
        if sym in text:
            return code
    m = _CURRENCY_CODE.search(text)
    if m:
        return m.group(1).upper()
    # Indian restaurant receipts often lose the rupee glyph during OCR, but the
    # CGST/SGST/IGST labels are a reliable signal that amounts are denominated in INR.
    if re.search(r"\b(?:CGST|SGST|IGST|FSSAI)\b", text, re.I):
        return "INR"
    if re.search(r"\bRs[.,]?\s*\d", text, re.I):
        return "INR"
    return "USD"


def _first_match(pattern: re.Pattern[str], text: str) -> str | None:
    m = pattern.search(text)
    if not m:
        return None
    return m.group(1).strip()


def _parse_line_items(lines: list[str]) -> list[ParsedLineItem]:
    # pdfplumber may emit both plain text and a pipe-delimited table for the
    # same rows. Only deduplicate *between* renderings: two purchases with
    # identical names and prices in a single table are both real items.
    plain: list[ParsedLineItem] = []
    table: list[ParsedLineItem] = []
    numbered = any(_has_table_header(line) and line.startswith("#") for line in lines)
    for raw in lines:
        line = re.sub(r"\s*\|\s*", " ", raw).strip()
        if not line or _SKIP_LINE.match(line):
            continue
        quantity = unit_price = None
        if match := _LINE_QTY.fullmatch(line) or _RECEIPT_ITEM_ROW.fullmatch(line):
            desc, qty, rate, amount = match.groups()
            quantity = float(qty)
            unit_price = _to_decimal(rate)
        elif match := _LINE_DESC_AMT.fullmatch(line):
            desc, amount = match.groups()
        elif match := _LINE_AMT_DESC.fullmatch(line):
            amount, desc = match.groups()
        else:
            continue
        if numbered:
            desc = re.sub(r"^\d+[.)]?\s+", "", desc)
        desc = " ".join(desc.split())
        value = _to_decimal(amount)
        if not desc or not value or value <= 0:
            continue
        destination = table if "|" in raw else plain
        destination.append(ParsedLineItem(
            description=desc, quantity=quantity, unit_price=unit_price, amount=value
        ))

    counts = Counter((item.description.casefold(), item.amount) for item in plain)
    for item in table:
        key = (item.description.casefold(), item.amount)
        if counts[key]:
            counts[key] -= 1
        else:
            plain.append(item)
    return plain


def _invoice_dates(text: str) -> tuple[str | None, str | None]:
    def normalize(value: str | None) -> str | None:
        if not value or not re.search(r"[A-Za-z]", value):
            return value
        for fmt in ("%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y"):
            try:
                return datetime.strptime(value.replace(",", ""), fmt).date().isoformat()
            except ValueError:
                continue
        return value

    labeled_due = re.search(rf"\bDue(?:\s+Date)?\s*:?\s*{_DATE.pattern}", text, re.I)
    due = labeled_due.group(1) if labeled_due else None
    dates = _DATE.findall(text)
    if len(dates) >= 2 and re.search(r"invoice\s+date\s+due\s+date", text, re.I):
        due = dates[1]
    return normalize(dates[0] if dates else None), normalize(due)


def _prepare_receipt_table_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Join wrapped item descriptions around OCR rows with aligned numeric columns.

    Receipt OCR frequently puts the first line of a description beside its price,
    then emits the remaining description words on following lines before the next
    priced row. Those continuation lines belong to the previous item, not a new row.
    """
    header_index = next(
        (
            index
            for index, line in enumerate(lines)
            if _has_table_header(line)
        ),
        None,
    )
    if header_index is None:
        return lines, False

    end_index = len(lines)
    for index in range(header_index + 1, len(lines)):
        line = lines[index]
        boundary_line = line.strip(" ,:.;|")
        if (
            re.match(r"^(?:sub\s*$|subtotal\b|grand\s*total\b|total\b)", boundary_line, re.I)
            or re.match(r"^(?:c?gst|sgst|igst|tax|vat)\b", boundary_line, re.I)
        ):
            end_index = index
            break

    parsed_rows: list[dict[str, str]] = []
    pending_description: list[str] = []

    def flush_pending() -> list[str]:
        fragments = [
            fragment.strip(" ,:.;|")
            for fragment in pending_description
            if fragment.strip(" ,:.;|")
            and not re.fullmatch(r"(?:e{2,}|[-_=~.·•]+)", fragment.strip(), re.I)
        ]
        return fragments

    for line in lines[header_index + 1 : end_index]:
        if _has_table_header(line):
            continue
        if "|" in line:
            # A second table rendering is handled by _parse_line_items.
            return lines, True
        match = _RECEIPT_ITEM_ROW.match(line)
        if not match:
            # Ignore a repeated table header, but retain otherwise unpriced text as
            # a likely wrapped description line. OCR divider artifacts are handled
            # separately so they do not contaminate the last real product name.
            if _LINE_DESC_AMT.fullmatch(line) or _LINE_AMT_DESC.fullmatch(line):
                return lines, True
            pending_description.append(line.strip())
            continue

        description = match.group("description").strip(" |:-")
        fragments = flush_pending()
        if parsed_rows and fragments:
            parsed_rows[-1]["description"] = " ".join(
                [parsed_rows[-1]["description"], *fragments]
            ).strip()
        # Text between the table header and first priced row is commonly OCR
        # noise from the table's horizontal rule. Do not prepend it to the first
        # product; that would turn a clean item name into a gibberish description.
        pending_description.clear()

        parsed_rows.append(
            {
                "description": description,
                "quantity": match.group("quantity"),
                "unit_price": match.group("unit_price"),
                "amount": match.group("amount"),
            }
        )

    trailing_fragments = flush_pending()
    if trailing_fragments and parsed_rows:
        parsed_rows[-1]["description"] = " ".join(
            [parsed_rows[-1]["description"], *trailing_fragments]
        ).strip()

    if not parsed_rows:
        # Keep the old line-based parser as a fallback, but let the caller know a
        # table was present so a printed grand total isn't fabricated into an item.
        return lines, True

    canonical_rows = [
        f"{row['description']} {row['quantity']} x {row['unit_price']} = {row['amount']}"
        for row in parsed_rows
        if row["description"]
    ]
    return [*lines[: header_index + 1], *canonical_rows, *lines[end_index:]], True


def _infer_receipt_vendor(lines: list[str]) -> str | None:
    """Use a plausible title line above a receipt table when no vendor label exists."""
    header_index = next(
        (
            index
            for index, line in enumerate(lines)
            if _has_table_header(line)
        ),
        None,
    )
    if header_index is None:
        return None

    for line in lines[:header_index]:
        candidate = line.strip(" -|:")
        if not candidate or len(candidate) > 100:
            continue
        if not re.search(r"[A-Za-z]{3}", candidate):
            continue
        if re.search(
            r"\b(?:fssai|gstin|gst|lic(?:ence|ense)?\s*no|phone|mobile|email|www|https?://|"
            r"road|rd\.?|street|st\.?|main\s*road|address|invoice|bill\s*no|date|cashier|"
            r"table\s*no|total|subtotal|grand\s*total|dine\s*in)\b",
            candidate,
            re.I,
        ):
            continue
        # A plausible title/header fallback must not contain digit-heavy OCR
        # fragments (for example "itera ok 5 6 aad 5"). Receipt identity fields
        # are extracted by their dedicated patterns, so numbers here are noise.
        if re.search(r"\d", candidate):
            continue
        tokens = re.findall(r"[A-Za-z]+", candidate)
        title_case_tokens = sum(
            token[0].isupper() and token[1:].islower()
            for token in tokens
            if len(token) > 1
        )
        # OCR may convert a horizontal rule/logo into several short uppercase
        # fragments ("SSE ESS SR aR ER"). Prefer a plausible title-like line.
        if len(tokens) >= 4 and title_case_tokens == 0 and sum(token.isupper() for token in tokens) >= len(tokens) - 1:
            continue
        if len(tokens) >= 4 and title_case_tokens == 0 and sum(len(token) <= 3 for token in tokens) >= len(tokens) - 1:
            continue
        # First plausible title-like line before the address/details is the receipt merchant.
        return candidate
    return None


def _confidence(
    items: list[ParsedLineItem],
    total: Decimal | None,
    warnings: list[str] | None = None,
) -> str:
    if not items:
        return "low"
    if warnings or total is None:
        return "medium"
    return "high"


def parse_invoice_text(
    text: str,
    *,
    source_type: str,
    filename: str,
    warnings: list[str] | None = None,
) -> ParseInvoiceResult:
    warnings = list(warnings or [])
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    # Tesseract commonly turns a small ₹ glyph into a lowercase "n" (as in
    # "n1,499.00"). Only replace it when it directly prefixes a money value,
    # never in ordinary prose such as vendor names or descriptions.
    normalized = re.sub(r"(?<![A-Za-z])n\s*(?=\d[\d,]*\.\d{2}\b)", "₹", normalized)
    # Occasionally OCR inserts a spurious digit between "Grand Total" and the
    # amount (e.g. "Grand Total 7 1029.00"). Strip only that narrow, label-adjacent
    # artifact before extracting totals; keep the original preview for user review.
    total_text = re.sub(
        r"(?im)^(\s*grand\s*total)\s+\d{1,3}\s+(?=(?:₹\s*)?[\d,]+[.,]\d{2}\s*$)",
        r"\1 ",
        re.sub(r"(?im)^\s*sub\s*\ntotal\b", "Subtotal", normalized.replace("|", " ")),
    )
    lines = [ln.strip() for ln in normalized.split("\n") if ln.strip()]
    item_parse_lines, has_item_table = _prepare_receipt_table_lines(lines)

    currency = _detect_currency(normalized)
    invoice_number = _first_match(_INV_NUM, normalized)
    if not invoice_number:
        invoice_number = _first_match(
            re.compile(r"(?im)^invoice\s+(?:no\.?|number|#)\s+invoice\s+date[^\n]*\n([\w/-]+)"),
            normalized,
        )
    invoice_date, due_date = _invoice_dates(normalized)
    vendor_name = _first_match(_VENDOR, normalized)
    if vendor_name is None and has_item_table:
        vendor_name = _infer_receipt_vendor(lines)
    bill_to = _first_match(_BILL_TO, normalized)
    if not bill_to:
        bill_to = _first_match(
            re.compile(r"(?im)^bill\s+to\s+payment\s+method[^\n]*\n(.+?)\s+(?:UPI|cash|card|credit|debit|bank)\b"),
            normalized,
        )

    line_items = _parse_line_items(item_parse_lines)

    subtotal = _to_decimal(_first_match(_SUBTOTAL, normalized) or "")
    # "Total tax" is an aggregate, often printed after the GST breakdown.
    # Repeated footer cells in extracted tables must not double any charge.
    tax_lines: dict[str, Decimal] = {}
    for line in lines:
        match = _TAX_LINE.fullmatch(line.replace("|", " ").strip())
        if match:
            label = " ".join(match.group("label").upper().replace("(", "").replace(")", "").split())
            amount = _to_decimal(match.group("amount"))
            if amount is not None:
                tax_lines[label] = amount
    tax_breakdown = [
        TaxBreakdownItem(label=label, amount=amount)
        for label, amount in tax_lines.items()
        if label.startswith(("CGST", "SGST", "IGST"))
    ]
    if tax_breakdown:
        tax = sum((component.amount for component in tax_breakdown), Decimal(0))
    elif "TOTAL TAX" in tax_lines:
        tax = tax_lines["TOTAL TAX"]
    else:
        tax = sum(tax_lines.values(), Decimal(0)) if tax_lines else None
    total_matches = [_to_decimal(m.group(1)) for m in _TOTAL.finditer(total_text)]
    total_matches = [t for t in total_matches if t is not None]
    total = total_matches[-1] if total_matches else None

    if not line_items and total is not None and not has_item_table:
        line_items.append(ParsedLineItem(description="Invoice total (single line)", amount=total))
        warnings.append(
            "No individual line items were detected; the printed total is retained as a placeholder. "
            "Review the invoice before exporting it."
        )

    item_sum = sum((item.amount for item in line_items), start=Decimal("0"))
    if line_items and total is None:
        total = item_sum + (tax or Decimal("0"))
    elif line_items and total is not None:
        # When OCR mangles the subtotal label, item arithmetic can recover it
        # safely if the independently read tax and grand total agree exactly.
        arithmetic_subtotal_is_verified = (
            tax is not None and abs((item_sum + tax) - total) <= Decimal("0.02")
        )
        if arithmetic_subtotal_is_verified and (
            subtotal is None or abs(item_sum - subtotal) > Decimal("0.02")
        ):
            if subtotal is not None:
                warnings.append(
                    f"OCR subtotal {subtotal:.2f} did not match the line-item sum {item_sum:.2f}; "
                    "the subtotal was reconstructed from the itemized rows and verified against tax and grand total."
                )
            else:
                warnings.append(
                    "The printed subtotal was not reliably read by OCR; it was reconstructed from itemized rows "
                    "and verified against tax and grand total."
                )
            subtotal = item_sum
        elif subtotal is None and tax is None and abs(item_sum - total) > Decimal("0.02"):
            subtotal = item_sum

    if not line_items:
        warnings.append("No line items detected — edit fields manually or upload a clearer document.")
    elif subtotal is not None and abs(item_sum - subtotal) > Decimal("0.02"):
        warnings.append(
            f"Line-item amounts sum to {item_sum:.2f}, which does not match the printed "
            f"subtotal {subtotal:.2f}. Review OCR before exporting."
        )
    if subtotal is not None and tax is not None and total is not None:
        if abs((subtotal + tax) - total) > Decimal("0.02"):
            warnings.append(
                f"Printed subtotal plus tax ({subtotal + tax:.2f}) does not match the printed "
                f"total ({total:.2f}). Review the extracted fields."
            )

    invoice = StructuredInvoice(
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        due_date=due_date,
        vendor_name=vendor_name,
        bill_to=bill_to,
        currency=currency,
        line_items=line_items,
        subtotal=subtotal,
        tax=tax,
        tax_breakdown=tax_breakdown,
        total=total,
    )

    preview = normalized[:2000] + ("…" if len(normalized) > 2000 else "")

    return ParseInvoiceResult(
        source_type=source_type,
        filename=filename,
        confidence=_confidence(line_items, total, warnings),
        extracted_text_preview=preview,
        invoice=invoice,
        warnings=warnings,
    )
