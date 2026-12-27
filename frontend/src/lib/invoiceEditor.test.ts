import { describe, expect, it } from "vitest";
import { editorDate, lineAmount, summarize, type Draft } from "./invoiceEditor";
import { invoiceCsv } from "./invoiceCsv";

const sample: Draft = {
  vendor_name: null, invoice_number: null, invoice_date: null, due_date: null,
  bill_to: null, notes: null, currency: "INR", subtotal: "6595", total: "7782.10",
  tax: null, tax_breakdown: [{label:"CGST",amount:"593.55"}, {label:"SGST",amount:"593.55"}],
  line_items: [
    { description:"Other items", quantity:null, unit_price:null, amount:"4997.00" },
    { description:"Wireless mouse", quantity:"2", unit_price:"799", amount:"1598.00" },
  ],
};

describe("invoice editor", () => {
  it("formats day-first and year-first dates for native date inputs", () => {
    expect(editorDate("28/11/25")).toBe("2025-11-28");
    expect(editorDate("2026/8/23")).toBe("2026-08-23");
    expect(editorDate("31/02/2026")).toBe("31/02/2026");
  });

  it("preserves quoted invoice fields and escapes formulas in exported CSV", () => {
    const csv = invoiceCsv({...sample, line_items: [], vendor_name: 'Shop "A", Ltd', bill_to: "=1+1"});
    expect(csv).toContain('"Shop ""A"", Ltd"');
    expect(csv).toContain("'=1+1");
  });

  it("includes GST exactly once with or without an explicit total tax", () => {
    for (const tax of [null, "1187.10"]) {
      const result = summarize({ ...sample, tax });
      expect(result.invalid).toBe(false);
      expect(result.changed).toBe(false);
      expect(result.total.toFixed(2)).toBe("7782.10");
    }
  });

  it("rounds fractional quantities consistently with the PDF renderer", () => {
    expect(lineAmount({...sample.line_items[1], quantity:"1.5", unit_price:"0.19"})).toBe("0.28");
    expect(lineAmount({...sample.line_items[1], quantity:"1.5", unit_price:"0.17"})).toBe("0.26");
  });

  it("flags invalid quantities, mismatched amounts, and invalid tax", () => {
    for (const quantity of ["", "0", "-1", "1", "abc"]) {
      expect(summarize({...sample, line_items:[{...sample.line_items[1],quantity}]}).invalid).toBe(true);
    }
    expect(summarize({...sample,tax:"-2"}).invalidTax).toBe(true);
    expect(summarize({...sample,tax:"4.123"}).invalidTax).toBe(true);
    expect(summarize({...sample,tax:"50"}).changed).toBe(true);
  });
});
