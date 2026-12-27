import { useState } from "react";
import { useAuth } from "../lib/auth";
import { useNavigate } from "react-router-dom";
import { invoiceCsv } from "../lib/invoiceCsv";
import { storePendingInvoice, apiFetch, authHeaders, downloadBlob, readApiError, type StructuredInvoice } from "../lib/api";
import { sanitizeDownloadBaseName } from "../lib/filename";

type Props = { metadata: Record<string, string> };

export default function InvoiceExportActions({ metadata }: Props) {
  const { token } = useAuth();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [customFilename, setCustomFilename] = useState("");
  let invoice: StructuredInvoice | null = null;
  try {
    invoice = metadata.invoice_payload ? (JSON.parse(metadata.invoice_payload) as StructuredInvoice) : null;
  } catch {
    invoice = null;
  }
  if (!invoice?.line_items?.length || !token) return null;
  const structured = invoice;
  const defaultBaseName = `invoice-${structured.invoice_number || "draft"}`;
  const downloadBaseName = () => sanitizeDownloadBaseName(customFilename, defaultBaseName);

  async function downloadPdf() {
    setBusy(true);
    setError(null);
    try {
      const response = await apiFetch("/api/invoices/pdf/structured", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(structured),
      });
      if (!response.ok) throw new Error(await readApiError(response, "PDF download failed"));
      downloadBlob(await response.blob(), `${downloadBaseName()}.pdf`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "PDF download failed");
    } finally {
      setBusy(false);
    }
  }

  function downloadCsv() {
    setError(null);
    downloadBlob(new Blob([invoiceCsv(structured)], { type: "text/csv;charset=utf-8" }), `${downloadBaseName()}.csv`);
  }

  return (
    <div className="invoice-export-actions">
      <details>
      <summary>Customize filename</summary>
      <label className="invoice-export-filename">
        Download filename
        <input
          type="text"
          value={customFilename}
          onChange={(event) => setCustomFilename(event.target.value)}
          placeholder={defaultBaseName}
          maxLength={120}
          aria-label="Custom invoice download filename"
        />
        <small>Optional; leave blank to use {defaultBaseName}.</small>
      </label>
      </details>
      <button type="button" className="btn-secondary sm" onClick={() => {
        storePendingInvoice(structured);
        navigate("/settings#invoices");
      }}>Edit in Studio</button>
      <button type="button" className="btn-primary sm" disabled={busy} onClick={() => void downloadPdf()}>{busy ? "Preparing…" : "Download PDF"}</button>
      <button type="button" className="btn-secondary sm" disabled={busy} onClick={downloadCsv}>Download CSV</button>
      {error && <p className="error-text" role="alert">{error}</p>}
    </div>
  );
}
