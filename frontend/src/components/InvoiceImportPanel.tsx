import { useEffect, useState } from "react";
import { useAuth } from "../lib/auth";
import {
  apiFetch,
  authHeaders,
  authHeadersMultipart,
  downloadBlob,
  readApiError,
  takePendingInvoice,
  type ParseInvoiceResult,
  type StructuredInvoice,
} from "../lib/api";
import { sanitizeDownloadBaseName } from "../lib/filename";

import { invoiceCsv } from "../lib/invoiceCsv";
import { type Draft, invoiceDraft, lineAmount, summarize } from "../lib/invoiceEditor";

type Props = {
  active: boolean;
  onStatus: (msg: string | null) => void;
  onError: (msg: string | null) => void;
};

const EMPTY: StructuredInvoice = {
  invoice_number: null,
  invoice_date: null,
  due_date: null,
  vendor_name: null,
  bill_to: null,
  currency: "INR",
  line_items: [{description: "", quantity: 1, unit_price: null, amount: "" }],
  subtotal: null,
  tax: null,
  total: null,
  notes: null,
};

export default function InvoiceImportPanel({ active, onStatus, onError }: Props) {
  const { token } = useAuth();
  const [file, setFile] = useState<File | null>(null);
  const [parseResult, setParseResult] = useState<ParseInvoiceResult | null>(null);
  const [invoice, setInvoice] = useState<Draft>(EMPTY);
  const [operation, setOperation] = useState<"import" | "pdf" | null>(null);
  const loading = operation !== null;
  const [customFilename, setCustomFilename] = useState("");

  useEffect(() => {
    if (!active) return;
    // Taking the value removes it so a later visit cannot resurrect an old
    // invoice, and logout clears any value that was never opened here.
    const saved = takePendingInvoice<StructuredInvoice>();
    if (!saved || !Array.isArray(saved.line_items)) return;
    setInvoice(invoiceDraft(saved));
    onStatus("Invoice loaded from chat. Review it before downloading.");
  }, [active, onStatus]);

  async function parseUpload() {
    if (!token || !file) return;
    onError(null);
    onStatus(null);
    setOperation("import");
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await apiFetch(/\.csv$/i.test(file.name) ? "/api/invoices/parse/csv" : "/api/invoices/parse", {
        method: "POST",
        headers: authHeadersMultipart(token),
        body: form,
      });
      if (!res.ok) throw new Error(await readApiError(res, "Invoice parse failed"));
      const data = (await res.json()) as ParseInvoiceResult;
      setParseResult(data);
      setInvoice(invoiceDraft(data.invoice));
      onStatus(
        `Parsed ${data.source_type.toUpperCase()} invoice (${data.confidence} confidence) — ${data.invoice.line_items.length} line items.`,
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : "Parse failed");
    } finally {
      setOperation(null);
    }
  }

  function exportData(): StructuredInvoice {
    return {
      ...invoice,
      line_items: invoice.line_items.map(line => ({
        ...line, quantity: line.quantity == null ? null : Number(line.quantity),
      })),
      subtotal: subtotal.toFixed(2),
      total: total.toFixed(2),
    };
  }

  function filename() {
    return sanitizeDownloadBaseName(customFilename, `invoice-${invoice.invoice_number || "export"}`);
  }

  function downloadCsv() {
    onError(null);
    downloadBlob(new Blob([invoiceCsv(exportData())], {type: "text/csv;charset=utf-8"}), filename() + ".csv");
    onStatus("CSV downloaded.");
  }

  async function downloadPdf() {
    if (!token || invoice.line_items.length === 0) return;
    onError(null);
    onStatus(null);
    setOperation("pdf");
    try {
      const res = await apiFetch("/api/invoices/pdf/structured", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(exportData()),
      });
      if (!res.ok) throw new Error(await readApiError(res, "PDF generation failed"));
      downloadBlob(await res.blob(), filename() + ".pdf");
      onStatus("PDF downloaded.");
    } catch (err) {
      onError(err instanceof Error ? err.message : "PDF failed");
    } finally {
      setOperation(null);
    }
  }

  function updateField<K extends keyof Draft>(key: K, value: Draft[K]) {
    setInvoice((prev) => ({
      ...prev,
      [key]: value,
      // Editing the aggregate tax manually invalidates the extracted component
      // breakdown. Let the user override tax without producing a stale mismatch.
      ...(key === "tax" ? { tax_breakdown: [] } : {}),
    }));
  }

  function addLineItem() {
    updateField("line_items", [...invoice.line_items, { description: "", quantity: 1, unit_price: null, amount: "" }]);
  }

  function removeLineItem(index: number) {
    updateField("line_items", invoice.line_items.filter((_, idx) => idx !== index));
  }

  const { subtotal, tax, total, invalid, invalidTax, changed } = summarize(invoice);
  const validCurrency = /^[A-Z]{3}$/.test(invoice.currency);
  const unrecognizedDate = [invoice.invoice_date, invoice.due_date].find(value =>
    value && (!/^\d{4}-\d\d-\d\d$/.test(value) || !Number.isFinite(Date.parse(value)) ||
      !new Date(value).toISOString().startsWith(value)));
  const badDates = Boolean(unrecognizedDate || (invoice.invoice_date && invoice.due_date && invoice.due_date < invoice.invoice_date));

  const exportDisabled = loading || invoice.line_items.length === 0 || invalid || invalidTax || !validCurrency || badDates;

  function updateLine(index: number, changes: Partial<Draft["line_items"][number]>) {
    const next = [...invoice.line_items];
    const item = { ...next[index], ...changes };
    if ("quantity" in changes || "unit_price" in changes) {
      const computed = lineAmount(item);
      if (computed !== null) item.amount = computed;
      else if (lineAmount(next[index]) !== null) item.amount = "";
    }
    next[index] = item;
    updateField("line_items", next);
  }

  return (
    <section className="settings-card invoice-card">
      <h2>Invoice Studio</h2>
      <p className="muted">
        Create an invoice or import a file to review and edit.
      </p>

      <div className="invoice-structured invoice-create-form">

        <div className="invoice-fields">
          <label>Invoice #<input value={invoice.invoice_number ?? ""} placeholder="INV-1001" onChange={(e) => updateField("invoice_number", e.target.value || null)} /></label>
          <label>Date<input type="date" value={invoice.invoice_date ?? ""} onChange={(e) => updateField("invoice_date", e.target.value || null)} /></label>
          <label>Due date<input type="date" value={invoice.due_date ?? ""} onChange={(e) => updateField("due_date", e.target.value || null)} /></label>
          <label>Your business<input value={invoice.vendor_name ?? ""} placeholder="Acme Studio" onChange={(e) => updateField("vendor_name", e.target.value || null)} /></label>
          <label>Bill to<input value={invoice.bill_to ?? ""} placeholder="Client name" onChange={(e) => updateField("bill_to", e.target.value || null)} /></label>
          <label>Currency<input maxLength={3} value={invoice.currency} onChange={(e) => updateField("currency", e.target.value.toUpperCase())} /></label>
        </div>
        <div className="invoice-table-wrap">
          <table className="invoice-editor-table">
            <thead><tr><th>Item / service</th><th>Qty</th><th>Rate</th><th>Amount</th><th aria-label="Actions" /></tr></thead>
            <tbody>{invoice.line_items.map((li, idx) => (
              <tr key={idx}>
                <td><input aria-label={`Item ${idx + 1} description`} value={li.description} placeholder="Service or item" onChange={(e) => updateLine(idx, { description: e.target.value })} /></td>
                <td><input aria-label={`Item ${idx + 1} quantity`} inputMode="decimal" value={li.quantity ?? ""} placeholder="1" onChange={(e) => updateLine(idx, { quantity: e.target.value || null })} /></td>
                <td><input aria-label={`Item ${idx + 1} rate`} inputMode="decimal" value={li.unit_price ?? ""} placeholder="0.00" onChange={(e) => updateLine(idx, { unit_price: e.target.value || null })} /></td>
                <td><input aria-label={`Item ${idx + 1} amount`} inputMode="decimal" readOnly={li.quantity != null && li.unit_price != null} value={li.amount} placeholder="0.00" onChange={(e) => updateLine(idx, { amount: e.target.value })} /></td>
                <td><button type="button" className="btn-icon" aria-label="Remove line item" onClick={() => removeLineItem(idx)}>×</button></td>
              </tr>
            ))}</tbody>
          </table>
        </div>
        <button type="button" className="btn-secondary sm" onClick={addLineItem}>+ Add line item</button>
        <div className="invoice-totals-editor">
          <label>GST / tax amount<input inputMode="decimal" value={invoice.tax ?? ""} placeholder="0.00" onChange={(e) => updateField("tax", e.target.value || null)} /></label>
          <dl>
            <div><dt>Subtotal</dt><dd>{subtotal.toFixed(2)} {invoice.currency}</dd></div>
            <div><dt>{invoice.tax_breakdown?.length ? "Total tax" : "Tax"}</dt><dd>{tax?.toFixed(2) ?? "—"} {invoice.currency}</dd></div>
            <div className="grand-total"><dt>Total</dt><dd>{total.toFixed(2)} {invoice.currency}</dd></div>
          </dl>
          {invoice.tax_breakdown && invoice.tax_breakdown.length > 0 && (
            <dl className="invoice-tax-breakdown">
              {invoice.tax_breakdown.map((component, index) => (
                <div key={`${component.label}-${index}`}>
                  <dt>{component.label}</dt>
                  <dd>{(Number(component.amount) || 0).toFixed(2)} {invoice.currency}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
        {changed && <p className="status-text">Original total was {invoice.total}. The PDF will use the recalculated total of {total.toFixed(2)} {invoice.currency}.</p>}
        {invalidTax && <p className="error-text">Enter tax as a non-negative amount with up to two decimal places.</p>}
        {!validCurrency && <p className="error-text">Enter a three-letter currency code.</p>}
        {badDates && <p className="error-text">{unrecognizedDate
          ? "Check the imported date “" + unrecognizedDate + "” and select a valid date above."
          : "The due date must be on or after the invoice date."}</p>}
        {invalid && <p className="muted">Each row needs a description and a positive amount. Enter a quantity and rate to calculate the amount, or leave the rate blank to enter it manually.</p>}
        <label className="invoice-custom-filename">
          Download filename (optional)
          <input
            value={customFilename}
            onChange={(event) => setCustomFilename(event.target.value)}
            placeholder={`invoice-${invoice.invoice_number || "export"}`}
            maxLength={120}
            aria-label="Custom invoice download filename"
          />
          <small>Leave blank to use the invoice number or a default name.</small>
        </label>
        <div className="invoice-actions">

          <button type="button" className="btn-secondary" onClick={downloadCsv} disabled={exportDisabled}>Download CSV</button>
          <button type="button" className="btn-primary" onClick={downloadPdf} disabled={exportDisabled}>
            {operation === "pdf" ? "Preparing PDF…" : "Download invoice PDF"}
          </button>
        </div>
      </div>

      <label htmlFor="invoice-file">Import an existing invoice (PDF, CSV or image)</label>
      <input
        id="invoice-file"
        disabled={loading}
        type="file"
        accept=".pdf,.csv,image/png,image/jpeg,image/webp,image/jpg,image/tiff,image/bmp"
        onChange={(e) => setFile(e.target.files?.[0] ?? null)}
      />

      <div className="invoice-actions">
        <button type="button" className="btn-secondary" onClick={parseUpload} disabled={loading || !file}>
          {operation === "import" ? "Processing…" : "Import invoice"}
        </button>
      </div>

      {parseResult && parseResult.warnings.length > 0 && (
        <ul className="invoice-warnings">
          {parseResult.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}

      {parseResult && invoice.line_items.length > 0 && (
        <details className="invoice-structured parsed-invoice-details">
          <summary>Review parsed details</summary>
          <p className="muted">
            This preview reflects the changes you made above.
          </p>
          <div className="invoice-fields">
            <div><strong>Invoice #</strong><span>{invoice.invoice_number ?? "—"}</span></div>
            <div><strong>Date</strong><span>{invoice.invoice_date ?? "—"}</span></div>
            <div><strong>Vendor</strong><span>{invoice.vendor_name ?? "—"}</span></div>
            <div><strong>Bill to</strong><span>{invoice.bill_to ?? "—"}</span></div>
            <div><strong>Currency</strong><span>{invoice.currency}</span></div>
          </div>

          <table className="invoice-table">
            <thead>
              <tr>
                <th>Description</th>
                <th>Amount</th>
              </tr>
            </thead>
            <tbody>
              {invoice.line_items.map((li, idx) => (
                <tr key={`${li.description}-${idx}`}>
                  <td>{li.description || "—"}</td>
                  <td>{li.amount} {invoice.currency}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <p className="invoice-total">Total: {total.toFixed(2)} {invoice.currency}</p>

          <details className="invoice-preview">
            <summary>Extracted text preview</summary>
            <pre>{parseResult.extracted_text_preview}</pre>
          </details>
        </details>
      )}
    </section>
  );
}
