export function validateTransactionCsv(text: string) {
  if (text.length > 300_000) {
    throw new Error("The bank CSV exceeds 300,000 characters. Split it into smaller files with the same header.");
  }
  if (isInvoiceCsv(text)) throw new Error("This looks like an invoice. Open Invoice Studio to import it.");
}

// Match normalized column names, including FinMate's quoted CSV export.
export function isInvoiceCsv(text: string): boolean {
  const header = text.trimStart().split(/\r?\n/, 1)[0];
  const fields = new Set(header.split(",").map((cell) =>
    cell.trim().replace(/^"|"$/g, "").trim().toLowerCase().replace(/\s+/g, "_"),
  ));
  const has = (...names: string[]) => names.some((name) => fields.has(name));
  return !has("occurred_on", "transaction_date", "posted_date", "debit", "credit") &&
    has("invoice_number", "invoice_no", "invoice_date") && has("item", "description") && has("amount");
}
