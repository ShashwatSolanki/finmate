import type { StructuredInvoice } from "./api";

function quote(value: string | number | null | undefined): string {
  let text = String(value ?? "");
  // Quotation alone does not stop a spreadsheet evaluating a formula.
  if (typeof value === "string" && /^[\s\uFEFF]*[=+@-]/.test(text)) text = "'" + text;
  return '"' + text.replaceAll('"', '""') + '"';
}

export function invoiceCsv(structured: StructuredInvoice): string {
  const rows = [
    [
      "record_type",
      "invoice_number",
      "invoice_date",
      "due_date",
      "vendor",
      "bill_to",
      "currency",
      "description",
      "quantity",
      "unit_price",
      "amount",
      "subtotal",
      "tax",
      "tax_breakdown",
      "total",
      "notes",
    ],
    ...structured.line_items.map((item) => [
      "line_item",
      structured.invoice_number,
      structured.invoice_date,
      structured.due_date,
      structured.vendor_name,
      structured.bill_to,
      structured.currency,
      item.description,
      item.quantity,
      item.unit_price,
      item.amount,
      "",
      "",
      "",
      "",
      "",
    ]),
    [
      "summary",
      structured.invoice_number,
      structured.invoice_date,
      structured.due_date,
      structured.vendor_name,
      structured.bill_to,
      structured.currency,
      "",
      "",
      "",
      "",
      structured.subtotal,
      structured.tax,
      JSON.stringify(structured.tax_breakdown ?? []),
      structured.total,
      structured.notes,
    ],
  ];
  return rows.map(row => row.map(quote).join(",")).join("\n");
}
