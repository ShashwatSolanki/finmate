"""Regression coverage for imports, draft creation and scoped attachment reuse."""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app.agents.invoice_generator import (
    _expense_reporting_window,
    _invoice_from_recent_upload,
    _structured_from_message,
    run,
)
from app.db.models import ChatMessage, ChatSession
from app.invoice.csv_invoice import parse_invoice_csv
from app.invoice.parse_invoice import parse_invoice_text
from app.invoice.pdf_invoice import build_invoice_pdf_from_structured
from app.invoice.text_extract import extract_text_from_pdf


def test_numbered_invoice_preserves_fields_and_tax_across_pdf_roundtrip():
    text = """TAX INVOICE
TechMart Solutions
42 Innovation Road, Bengaluru
Invoice No. Invoice Date Due Date
INV-2026-00847 23 Aug 2026 30 Aug 2026
Bill To Payment Method Place of Supply
Arjun Mehta UPI Karnataka
# Description Qty Unit Price Amount
1 Wireless Keyboard 1 n1,499.00 n1,499.00
2 USB-C Hub 7-in-1 1 n2,199.00 n2,199.00
3 Laptop Stand 1 n1,299.00 n1,299.00
4 Wireless Mouse 2 n799.00 n1,598.00
Subtotal n6,595.00
CGST (9%) n593.55
SGST (9%) n593.55
Total n7,782.10
# | Description | Qty | Unit Price | Amount
1 | Wireless Keyboard | 1 | n1,499.00 | n1,499.00
2 | USB-C Hub 7-in-1 | 1 | n2,199.00 | n2,199.00
3 | Laptop Stand | 1 | n1,299.00 | n1,299.00
4 | Wireless Mouse | 2 | n799.00 | n1,598.00
CGST (9%) | n593.55
SGST (9%) | n593.55"""
    invoice = parse_invoice_text(text, source_type="pdf", filename="bill.pdf").invoice
    assert invoice.invoice_number == "INV-2026-00847"
    assert invoice.invoice_date == "2026-08-23"
    assert invoice.due_date == "2026-08-30"
    assert invoice.vendor_name == "TechMart Solutions"
    assert invoice.bill_to == "Arjun Mehta"
    assert [item.description for item in invoice.line_items] == [
        "Wireless Keyboard", "USB-C Hub 7-in-1", "Laptop Stand", "Wireless Mouse"
    ]
    assert invoice.line_items[-1].quantity == 2
    assert invoice.line_items[-1].unit_price == Decimal("799.00")
    assert invoice.subtotal == Decimal("6595")
    assert invoice.tax == Decimal("1187.10")
    assert [item.label for item in invoice.tax_breakdown] == ["CGST 9%", "SGST 9%"]
    assert invoice.total == Decimal("7782.10")
    pdf = build_invoice_pdf_from_structured(invoice, invoice_ref=invoice.invoice_number, bill_to_fallback="Client")
    actual_text, _warnings = extract_text_from_pdf(pdf)
    assert parse_invoice_text(actual_text, source_type="pdf", filename="copy.pdf").invoice == invoice


def test_export_keeps_rate_precision_and_does_not_fill_missing_buyer_with_owner_email():
    from app.api.routes.invoices import invoice_pdf_structured
    from app.invoice.schemas import ParsedLineItem, StructuredInvoice

    invoice = StructuredInvoice(line_items=[
        ParsedLineItem(description="Storage", quantity=1000, unit_price="0.1234", amount="123.40")
    ])
    pdf = invoice_pdf_structured(invoice, current=MagicMock(email="owner@example.com"))
    text, _ = extract_text_from_pdf(pdf.body)
    assert "0.1234" in text
    assert "owner@example.com" not in text
    assert "Bill to:" not in text


def test_same_description_can_repeat_without_duplicating_table_renderings():
    text = "Hosting 30.00\nHosting 30.00\nHosting | 30.00\nHosting | 30.00\nSubtotal 60.00\nTax 6.00"
    invoice = parse_invoice_text(text, source_type="pdf", filename="copy.pdf").invoice
    assert len(invoice.line_items) == 2
    assert invoice.total == Decimal("66")


def test_invoice_csv_repeated_totals_and_gst_components_are_counted_once():
    data = (
        "invoice_no,invoice_date,seller,buyer,item,quantity,unit_price,amount,subtotal,cgst,sgst,total,currency\n"
        "INV-42,2026-08-23,Shop,Buyer,Mouse,2,10.00,20.00,50.00,4.50,4.50,59.00,INR\n"
        "INV-42,2026-08-23,Shop,Buyer,Hub,1,30.00,30.00,50.00,4.50,4.50,59.00,INR"
    )
    invoice = parse_invoice_csv(data.encode(), "bill.csv").invoice
    assert invoice.invoice_number == "INV-42"
    assert invoice.vendor_name == "Shop"
    assert invoice.bill_to == "Buyer"
    assert len(invoice.line_items) == 2
    assert invoice.tax == Decimal("9")
    assert [item.label for item in invoice.tax_breakdown] == ["CGST", "SGST"]
    assert invoice.total == Decimal("59")


def test_finmate_csv_summary_roundtrip_keeps_breakdown_and_quoted_fields():
    data = (
        'record_type,invoice_number,due_date,description,quantity,unit_price,amount,subtotal,tax,tax_breakdown,total,notes\n'
        'line_item,INV-01,2026-09-01,"Consulting, August",2,250,500,,,,,\n'
        'summary,INV-01,2026-09-01,,,,,500,90,"[{""label"":""IGST 18%"",""amount"":""90""}]",590,"Thanks, team!"'
    )
    invoice = parse_invoice_csv(data.encode(), "bill.csv").invoice
    assert invoice.line_items[0].description == "Consulting, August"
    assert invoice.line_items[0].quantity == 2
    assert invoice.due_date == "2026-09-01"
    assert invoice.tax_breakdown[0].label == "IGST 18%"
    assert invoice.total == Decimal("590")
    assert invoice.notes == "Thanks, team!"


@pytest.mark.parametrize("data", [
    "invoice_no,item,amount\nA,Mouse,10\nB,Cable,20",
    "item,amount,currency\nMouse,10,INR\nCable,20,USD",
    "item,amount\nMouse,NaN",
    "item,amount,quantity\nMouse,10,two",
    "item,amount,total\nMouse,10,15",
    "item,amount,total\nMouse,10,0",
    "item,amount\nMouse,1,000",
])
def test_ambiguous_or_inconsistent_invoice_csv_rejected(data):
    with pytest.raises(ValueError):
        parse_invoice_csv(data.encode(), "bill.csv")


@pytest.mark.parametrize("message", [
    "Create an invoice for Acme: Website design 1200, hosting 300 with 18% GST.",
    "Create an invoice for Acme:\nWebsite design 1200\nhosting 300\nGST 18%",
    "Create an invoice for Acme:\n1200 Website design\n300 hosting\nGST 18%",
])
def test_compact_and_multiline_chat_keep_every_item_and_apply_requested_tax(message):
    invoice = _structured_from_message(message)
    assert invoice.bill_to == "Acme"
    assert [line.description for line in invoice.line_items] == ["Website design", "hosting"]
    assert invoice.subtotal == Decimal("1500")
    assert invoice.tax == Decimal("270")
    assert invoice.total == Decimal("1770")


def test_natural_quantity_first_invoice_in_chat():
    message = "Create an invoice for Arjun for 2 keyboards at INR 1000 each and 3 mice at INR 500 each with 18% GST"
    invoice = _structured_from_message(message)
    assert invoice.bill_to == "Arjun"
    assert [(i.description, i.quantity) for i in invoice.line_items] == [("keyboards", 2), ("mice", 3)]
    assert invoice.currency == "INR"
    assert invoice.total == Decimal("4130")
    assert "invoice_payload" in run(uuid4(), message, MagicMock()).metadata


def test_empty_client_request_does_not_invoice_unrelated_personal_expenses():
    db = MagicMock()
    response = run(uuid4(), "Create an invoice for Acme", db)
    assert "invoice_payload" not in response.metadata
    db.scalars.assert_not_called()


def test_expense_window_contains_thirty_dates_not_thirty_one():
    start, end, _label = _expense_reporting_window("my expenses")
    assert end == date.today()
    assert end - start == timedelta(days=29)


def test_invoice_lookup_scoped_to_chat_and_owner_with_complete_original_details(database):
    user_id, active, other = uuid4(), uuid4(), uuid4()
    with database.begin() as db:
        for chat_id, amount in [(active, 100), (other, 400)]:
            db.add(ChatSession(id=chat_id, user_id=user_id))
            invoice = _structured_from_message(f"Create invoice: Hosting 2 x INR {amount}")
            db.add(ChatMessage(
                session_id=chat_id, role="user", content="Uploaded invoice",
                metadata_={
                    "source": "invoice_import",
                    "invoice_payload": invoice.model_dump_json(),
                    "warnings": '["Check VAT"]',
                },
            ))
    with database() as db:
        db.info["chat_session_id"] = active
        saved = _invoice_from_recent_upload(db, user_id)
        assert saved.line_items[0].quantity == 2
        assert saved.line_items[0].unit_price == Decimal("100")
        assert saved.total == Decimal("200")
        assert "Check VAT" in saved.notes
        assert _invoice_from_recent_upload(db, uuid4()) is None
        db.info["chat_session_id"] = None
        assert _invoice_from_recent_upload(db, user_id) is None
