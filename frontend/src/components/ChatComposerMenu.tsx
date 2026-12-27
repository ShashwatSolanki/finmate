import { useEffect, useRef, useState } from "react";
import { useAuth } from "../lib/auth";
import { Download, Paperclip, FileText, Table2, MessagesSquare } from "lucide-react";
import { isInvoiceCsv, validateTransactionCsv } from "../lib/imports";
import {
  apiFetch,
  authHeaders,
  authHeadersMultipart,
  downloadBlob,
  readApiError,
  storePendingInvoice,
  type ChatMessage,
  type ParseInvoiceResult,
  type StructuredInvoice,
} from "../lib/api";

type Props = {
  disabled?: boolean;
  activeSessionId: string | null;
  messages: ChatMessage[];
  onImportStatus: (msg: string | null) => void;
  onImportError: (msg: string | null) => void;
  onBusyChange: (busy: boolean) => void;
  onInvoiceImported: (
    invoice: StructuredInvoice,
    source: string,
    sourceType: string,
    confidence: string,
    warnings: string[],
  ) => Promise<void>;
  onTransactionsImported: (
    rows: ImportedTransactionPreview[],
    source: string,
    importedCount: number,
    skippedCount: number,
    duplicateRowsSkipped: number,
    alreadyImported: boolean,
    sampleErrors: string[],
  ) => Promise<void>;
};

type ImportedTransactionPreview = {
  amount: string;
  currency: string;
  category: string | null;
  description: string | null;
  occurred_on: string;
};

export default function ChatComposerMenu({
  disabled,
  activeSessionId,
  messages,
  onImportStatus,
  onImportError,
  onBusyChange,
  onInvoiceImported,
  onTransactionsImported,
}: Props) {
  const { token } = useAuth();
  const [importOpen, setImportOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  const invoiceInputRef = useRef<HTMLInputElement>(null);
  const csvInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    function onDocClick(e: MouseEvent) {
      if (!menuRef.current?.contains(e.target as Node)) {
        setImportOpen(false);
        setExportOpen(false);
      }
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setImportOpen(false);
        setExportOpen(false);
      }
    }
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, []);

  async function handleInvoiceFile(file: File) {
    if (!token) return;
    setBusy(true);
    onBusyChange(true);
    onImportError(null);
    onImportStatus(null);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await apiFetch("/api/invoices/parse", {
        method: "POST",
        headers: authHeadersMultipart(token),
        body: form,
      });
      if (!res.ok) throw new Error(await readApiError(res, "Invoice parse failed"));
      const data = (await res.json()) as ParseInvoiceResult;
      // Keep the structured result available to Invoice Studio without turning a
      // file import into a second, slow chat/LLM request.
      storePendingInvoice(data.invoice);
      await onInvoiceImported(
        data.invoice,
        file.name,
        data.source_type,
        data.confidence,
        data.warnings ?? [],
      );
      // The saved attachment is visible in the conversation; avoid a second
      // floating status line that can visually collide with the fixed composer.
      onImportStatus(null);
    } catch (err) {
      onImportError(err instanceof Error ? err.message : "Invoice parse failed");
    } finally {
      setBusy(false);
      onBusyChange(false);
      setImportOpen(false);
    }
  }

  async function handleCsvFile(file: File) {
    if (!token) return;
    setBusy(true);
    onBusyChange(true);
    onImportError(null);
    onImportStatus(null);
    let transactionsWereImported = false;
    try {
      if (file.size > 12 * 1024 * 1024) throw new Error("Choose a file no larger than 12 MiB.");
      const csvText = await file.text();
      if (isInvoiceCsv(csvText)) {
        const form = new FormData();
        form.append("file", file);
        const invoiceResponse = await apiFetch("/api/invoices/parse/csv", {
          method: "POST",
          headers: authHeadersMultipart(token),
          body: form,
        });
        if (!invoiceResponse.ok) {
          throw new Error(await readApiError(invoiceResponse, "Invoice CSV parse failed"));
        }
        const invoiceData = (await invoiceResponse.json()) as ParseInvoiceResult;
        storePendingInvoice(invoiceData.invoice);
        await onInvoiceImported(
          invoiceData.invoice,
          file.name,
          invoiceData.source_type,
          invoiceData.confidence,
          invoiceData.warnings ?? [],
        );
        onImportStatus(null);
        return;
      }
      validateTransactionCsv(csvText);
      const res = await apiFetch("/api/transactions/import/csv", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({ csv_text: csvText }),
      });
      if (!res.ok) throw new Error(await readApiError(res, "CSV import failed"));
      const data = (await res.json()) as {
        imported_count: number;
        skipped_count: number;
        duplicate_rows_skipped?: number;
        already_imported?: boolean;
        sample_errors?: string[];
        imported_preview?: ImportedTransactionPreview[];
      };
      transactionsWereImported = data.imported_count > 0;
      if (data.imported_count > 0 || data.skipped_count > 0 || data.already_imported) {
        await onTransactionsImported(
          data.imported_preview ?? [],
          file.name,
          data.imported_count,
          data.skipped_count,
          data.duplicate_rows_skipped ?? 0,
          data.already_imported ?? false,
          data.sample_errors ?? [],
        );
        // A saved CSV attachment now records the import, so no floating success
        // status is needed above the composer.
        onImportStatus(null);
      } else {
        const sampleErrors = (data.sample_errors ?? []).slice(0, 2).join("; ");
        onImportError(
          `No transaction rows were imported from ${file.name}.` +
            (sampleErrors ? ` ${sampleErrors}` : ""),
        );
      }
    } catch (err) {
      const detail = err instanceof Error ? err.message : "CSV import failed";
      onImportError(
        transactionsWereImported
          ? `The transactions were imported, but FinMate couldn't save the CSV entry in chat history. ${detail}`
          : detail,
      );
    } finally {
      setBusy(false);
      onBusyChange(false);
      setImportOpen(false);
    }
  }

  async function exportTransactions() {
    if (!token) return;
    setBusy(true);
    onBusyChange(true);
    onImportError(null);
    try {
      const res = await apiFetch("/api/transactions/export/csv", { headers: authHeaders(token) });
      if (!res.ok) throw new Error(await readApiError(res, "Export failed"));
      const blob = await res.blob();
      downloadBlob(blob, "finmate-transactions.csv");
      onImportStatus("Transactions exported as CSV.");
    } catch (err) {
      onImportError(err instanceof Error ? err.message : "Export failed");
    } finally {
      setBusy(false);
      onBusyChange(false);
      setExportOpen(false);
    }
  }

  function exportConversation() {
    if (messages.length === 0) {
      onImportError("No messages to export.");
      return;
    }
    const title = activeSessionId ? `conversation-${activeSessionId.slice(0, 8)}` : "conversation";
    const body = messages
      .map((m) => {
        const who = m.role === "user" ? "You" : m.agent?.replace(/_/g, " ") || "FinMate";
        return `[${m.created_at}] ${who}:\n${m.content}`;
      })
      .join("\n\n---\n\n");
    downloadBlob(new Blob([body], { type: "text/plain;charset=utf-8" }), `${title}.txt`);
    onImportStatus("Conversation downloaded.");
    setExportOpen(false);
  }

  const isDisabled = disabled || busy;

  return (
    <div className="composer-toolbar" ref={menuRef}>
      <input
        ref={invoiceInputRef}
        type="file"
        accept=".pdf,image/png,image/jpeg,image/webp,image/jpg,image/tiff,image/bmp"
        hidden
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) void handleInvoiceFile(file);
        }}
      />
      <input
        ref={csvInputRef}
        type="file"
        accept=".csv,text/csv"
        hidden
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) void handleCsvFile(file);
        }}
      />

      <div className="composer-menu-wrap">
        <button
          type="button"
          className="composer-icon-btn"
          aria-label="Import file"
          aria-haspopup="true"
          aria-expanded={importOpen}
          aria-controls="composer-import-menu"
          title="Import invoice or CSV"
          disabled={isDisabled}
          onClick={() => {
            setExportOpen(false);
            setImportOpen((v) => !v);
          }}
        >
          <Paperclip/>
        </button>
        {importOpen && (
          <div className="composer-menu" id="composer-import-menu">
            <button
              type="button"
              autoFocus
              onClick={() => invoiceInputRef.current?.click()}
            >
              <FileText/>Invoice PDF or image
            </button>
            <button type="button" onClick={() => csvInputRef.current?.click()}>
              <Table2/>Transaction or invoice CSV
            </button>
          </div>
        )}
      </div>

      <div className="composer-menu-wrap">
        <button
          type="button"
          className="composer-icon-btn"
          aria-label="Export or download"
          aria-haspopup="true"
          aria-expanded={exportOpen}
          aria-controls="composer-export-menu"
          title="Export data"
          disabled={isDisabled}
          onClick={() => {
            setImportOpen(false);
            setExportOpen((v) => !v);
          }}
        >
          <Download/>
        </button>
        {exportOpen && (
          <div className="composer-menu" id="composer-export-menu">
            <button type="button" autoFocus onClick={() => void exportTransactions()}>
              <Table2/>Download transactions (CSV)
            </button>
            <button
              type="button"
              onClick={exportConversation}
              disabled={messages.length === 0}
            >
              <MessagesSquare/>Download conversation
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
