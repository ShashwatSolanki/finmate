import { expect, it } from "vitest";
import { isInvoiceCsv } from "./imports";

it("routes both supplier invoices and FinMate CSV exports to Invoice Studio", () => {
  expect(isInvoiceCsv("\uFEFFinvoice_no,invoice_date,item,amount")).toBe(true);
  expect(isInvoiceCsv('"record_type","invoice_number","description","amount","total"')).toBe(true);
  expect(isInvoiceCsv("Invoice Number,Description,Amount")).toBe(true);
});

it("keeps transaction files with similar headers in the ledger", () => {
  expect(isInvoiceCsv("transaction date,invoice_no,item,amount")).toBe(false);
  expect(isInvoiceCsv("invoice_notes,item_count,amount,date")).toBe(false);
});
