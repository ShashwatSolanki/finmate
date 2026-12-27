"""Structured invoice models shared by parser, API, and PDF builder."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field


class ParsedLineItem(BaseModel):
    description: str = Field(..., min_length=1, max_length=500)
    quantity: float | None = None
    unit_price: Decimal | None = None
    amount: Decimal = Field(..., description="Line total")


class TaxBreakdownItem(BaseModel):
    label: str = Field(..., min_length=1, max_length=80)
    amount: Decimal = Field(..., ge=0, description="Tax component amount")


class StructuredInvoice(BaseModel):
    invoice_number: str | None = None
    invoice_date: str | None = None
    due_date: str | None = None
    vendor_name: str | None = None
    bill_to: str | None = None
    currency: str = "USD"
    line_items: list[ParsedLineItem] = Field(default_factory=list)
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    tax_breakdown: list[TaxBreakdownItem] = Field(default_factory=list)
    total: Decimal | None = None
    notes: str | None = None


class ParseInvoiceResult(BaseModel):
    source_type: str  # pdf | image
    filename: str
    confidence: str  # high | medium | low
    extracted_text_preview: str
    invoice: StructuredInvoice
    warnings: list[str] = Field(default_factory=list)


def validate_invoice_totals(invoice: StructuredInvoice) -> None:
    """Reject inconsistent structured amounts before rendering a customer-facing artifact."""
    if not invoice.line_items:
        raise ValueError("At least one line item is required to generate a PDF.")

    item_sum = sum((item.amount for item in invoice.line_items), start=Decimal("0"))
    tolerance = Decimal("0.02")

    for index, item in enumerate(invoice.line_items, start=1):
        if item.quantity is not None and item.quantity <= 0:
            raise ValueError(f"Line item {index} quantity must be greater than zero.")
        if item.unit_price is not None and item.unit_price < 0:
            raise ValueError(f"Line item {index} unit price cannot be negative.")
        if item.quantity is not None and item.unit_price is not None:
            expected_amount = (
                Decimal(str(item.quantity)) * item.unit_price
            ).quantize(Decimal("0.01"))
            if abs(expected_amount - item.amount) > tolerance:
                raise ValueError(
                    f"Line item {index} amount ({item.amount:.2f}) does not match "
                    f"quantity × unit price ({expected_amount:.2f}). Correct the item before exporting."
                )

    if invoice.subtotal is not None and abs(item_sum - invoice.subtotal) > tolerance:
        raise ValueError(
            f"Invoice subtotal ({invoice.subtotal:.2f}) does not match the sum of line items "
            f"({item_sum:.2f}). Correct the invoice before exporting."
        )

    breakdown_tax = sum(
        (component.amount for component in invoice.tax_breakdown), start=Decimal("0")
    )
    if invoice.tax_breakdown and invoice.tax is not None and abs(breakdown_tax - invoice.tax) > tolerance:
        raise ValueError(
            f"Tax breakdown ({breakdown_tax:.2f}) does not match aggregate tax ({invoice.tax:.2f})."
        )

    if invoice.total is not None:
        base_amount = invoice.subtotal if invoice.subtotal is not None else item_sum
        effective_tax = invoice.tax if invoice.tax is not None else breakdown_tax
        expected_total = base_amount + effective_tax
        if abs(expected_total - invoice.total) > tolerance:
            raise ValueError(
                f"Invoice total ({invoice.total:.2f}) does not match subtotal/line items plus tax "
                f"({expected_total:.2f}). Correct the invoice before exporting."
            )
