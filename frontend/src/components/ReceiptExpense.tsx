import { useState, type FormEvent } from "react";
import { CheckCircle2, Plus } from "lucide-react";
import { apiFetch, authHeaders, readApiError, type ChatMessage, type StructuredInvoice } from "../lib/api";
import { useAuth } from "../lib/auth";
import { editorDate } from "../lib/invoiceEditor";

type Props = {
  sessionId: string;
  message: ChatMessage;
  invoice: StructuredInvoice;
  disabled: boolean;
  onBusy: (busy: boolean) => void;
  onSaved: (message: ChatMessage) => void;
};

export default function ReceiptExpense({ sessionId, message, invoice, disabled, onBusy, onSaved }: Props) {
  const { token } = useAuth();
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const [duplicate, setDuplicate] = useState(false);
  const meta = message.metadata ?? {};

  if (meta.transaction_id) {
    return <div className="expense-saved" role="status">
      <CheckCircle2/> Saved · {meta.expense_category} · {meta.expense_currency} {meta.expense_amount} · {meta.expense_date}
    </div>;
  }

  if (!open) {
    return <div className="expense-action">
      <small>Saved in chat only</small>
      <button className="btn-secondary sm" disabled={disabled} onClick={() => setOpen(true)}>
        <Plus/> Save as expense
      </button>
    </div>;
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (disabled || !token) return;
    const fields = Object.fromEntries(new FormData(event.currentTarget));
    onBusy(true);
    setError("");
    try {
      const response = await apiFetch(`/api/conversations/${sessionId}/invoice-imports/${message.id}/expense`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({ ...fields, confirm_duplicate: duplicate }),
      });
      if (!response.ok) {
        setDuplicate(response.status === 409);
        throw new Error(await readApiError(response, "Couldn't save this expense."));
      }
      onSaved(await response.json() as ChatMessage);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't save this expense.");
    } finally {
      onBusy(false);
    }
  }

  return (
    <form className="expense-review" onSubmit={save} onChange={() => {setDuplicate(false); setError("");}}>
      <strong>Review your purchase</strong>
      <small>Confirm what you paid, including tax. Your spending report uses the purchase date.</small>
      <fieldset disabled={disabled}>
        <label>Purchase date<input type="date" name="occurred_on" required
          defaultValue={meta.suggested_date ?? editorDate(invoice.invoice_date) ?? ""}/></label>
        <label>Category<input name="category" maxLength={64} required placeholder="e.g. Food"
          defaultValue={meta.suggested_category ?? ""}/></label>
        <label>Amount paid<input name="amount" type="number" min="0.01" step="0.01" required
          defaultValue={invoice.total ?? ""}/></label>
        <label>Currency<input name="currency" required pattern="[A-Za-z]{3,8}" maxLength={8}
          defaultValue={invoice.currency}/></label>
      </fieldset>
      {error && <p role="alert" className="error-text">{error}</p>}
      <div className="expense-action">
        <button type="button" disabled={disabled} onClick={() => {setOpen(false); setDuplicate(false); setError("");}}>Cancel</button>
        <button className="btn-primary sm" type="submit" disabled={disabled}>
          {duplicate ? "Save separate purchase" : "Confirm expense"}
        </button>
      </div>
    </form>
  );
}
