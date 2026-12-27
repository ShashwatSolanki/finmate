import Decimal from "decimal.js";
import type { ParsedLineItem, StructuredInvoice } from "./api";

type Line = Omit<ParsedLineItem, "quantity"> & { quantity: string | number | null };
export type Draft = Omit<StructuredInvoice, "line_items"> & { line_items: Line[] };

// A native date field renders a non-ISO date as blank, even if the draft
// still contains that value. Keep ambiguous or unknown formats visible.
export function editorDate(input: string | null) {
  if (!input) return null;
  const parts = input.match(/^(\d{1,4})[/-](\d{1,2})[/-](\d{1,4})$/);
  if (!parts) return input;
  const [, a, b, c] = parts;
  const yearFirst = a.length === 4;
  const year = yearFirst ? a : c.length === 2 ? (Number(c) >= 70 ? "19" : "20") + c : c;
  const month = yearFirst || Number(b) <= 12 ? b : a;
  const day = yearFirst ? c : Number(b) <= 12 ? a : b;
  const iso = [year, month.padStart(2, "0"), day.padStart(2, "0")].join("-");
  const date = new Date(iso);
  return Number.isFinite(date.valueOf()) && date.toISOString().startsWith(iso) ? iso : input;
}

export function invoiceDraft(invoice: StructuredInvoice): Draft {
  return {
    ...invoice,
    invoice_date: editorDate(invoice.invoice_date),
    due_date: editorDate(invoice.due_date),
  };
}

function decimal(value: string | number | null) {
  if (value == null || !/^\d*\.?\d+$/.test(String(value)) || !Number.isFinite(Number(value))) return null;
  return new Decimal(value);
}

export function lineAmount(line: Line) {
  const qty = decimal(line.quantity);
  const price = decimal(line.unit_price);
  return qty && price ? qty.times(price).toFixed(2, Decimal.ROUND_HALF_EVEN) : null;
}

export function summarize(draft: Draft) {
  let subtotal = new Decimal(0);
  let invalid = false;
  for (const line of draft.line_items) {
    const amount = decimal(line.amount);
    const expected = lineAmount(line);
    if (!line.description.trim() || !amount?.isPositive() || amount.isZero() ||
        (line.quantity != null && !decimal(line.quantity)?.gt(0)) ||
        (line.unit_price != null && !decimal(line.unit_price)) ||
        (expected != null && !amount.eq(expected)) || amount.decimalPlaces() > 2) invalid = true;
    if (amount) subtotal = subtotal.plus(amount);
  }
  const tax = draft.tax == null
    ? (draft.tax_breakdown ?? []).reduce((sum, component) => sum.plus(component.amount), new Decimal(0))
    : decimal(draft.tax);
  const total = subtotal.plus(tax ?? 0);
  return {
    subtotal, tax, total, invalid,
    invalidTax: !tax || tax.decimalPlaces() > 2,
    changed: draft.total != null && !total.eq(draft.total),
  };
}
