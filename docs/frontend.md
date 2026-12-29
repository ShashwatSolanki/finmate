# Frontend

## 1. Stack

The frontend uses React with Vite and TypeScript.

The application is organized around authenticated pages and reusable chat/invoice components.

## 2. Main pages

| Route | Purpose |
|---|---|
| `/login` | Sign in |
| `/register` | Create an account |
| `/chat` | Main assistant and conversation interface |
| `/dashboard` | Select a month and currency to review cash flow, spending and unusual expenses |
| `/transactions` | Search, add, edit and delete entries or review a bank statement PDF |
| `/plans` | Category budgets, recurring bills, savings goals, assets and liabilities |
| `/receipts` | Search saved invoice attachments and return to the original chat |
| `/portfolio` | Manage holdings and prices |
| `/settings` | Financial profile, imports, portfolio and Invoice Studio |

## 3. Important components

Examples include:

- `ChatSidebar.tsx`
- `ChatComposerMenu.tsx`
- `InvoiceExportActions.tsx`
- `MessageMetadata.tsx`
- `InvoiceImportPanel.tsx`

## 4. Chat page

The chat interface is responsible for:

1. loading persisted conversations
2. selecting/creating conversations
3. sending authenticated chat requests
4. displaying user and assistant turns
5. showing the selected/responding agent
6. displaying metadata
7. showing invoice export actions when artifacts exist
8. supporting document/CSV import from the composer

The backend response contains machine-readable agent tags and a JSON metadata tail. The API strips those protocol lines while preserving paragraphs, headings, and one-row-per-line portfolio output. Conversation history is ordered deterministically; existing rows with identical timestamps are displayed with the user turn first.

A prompt appears in **Recent chats** as soon as it is sent. Switch chats or open another page while it runs. A reply moves from **Replying…** to **Reply ready**. After the server accepts a prompt, the tab stores its job ID and can reconnect on refresh. Refreshing before acceptance or restarting the backend can interrupt recovery. Check history before resending. Stop returns the prompt to the composer if the server has not saved the reply yet.

**Edit & resend** copies a prompt into the composer. **Regenerate** submits another turn and uses the resolved question for short spending follow-ups. Rate an answer with **Helpful** or **Needs work**. Draft text streams while the model writes. Validation can replace a draft. Search matches chat titles and message text. Pins are local to this browser and account. Switch themes in the sidebar.

Spending cards show one currency at a time. For multiple categories, toggle between amounts and percentage shares. Smaller categories beyond the first eight are grouped together. The transaction link opens all debits for the displayed currency and period.

### Reading financial figures

Dashboard values use the selected currency. Net worth uses current manually entered assets minus liabilities and excludes portfolio holdings. The savings score runs from zero at break-even to 100 at a 20% savings rate. It requires both recorded income and expenses. Unusual expenses exceed twice the earlier category median, based on at least three debits before the selected month.

When full-month category limits exist, the illustrative health score weights savings at 70% and the percentage of limits met at 30%. Otherwise the savings score stands alone. A separate alert highlights categories up at least 50% versus the previous calendar month when both have expenses. Partial records can distort either comparison.

Budget limits match category names ignoring case and apply across the inclusive date range. Edit older budgets to confirm their currency. Goal forecasts assume fixed monthly deposits without interest. Bills can repeat weekly, monthly, quarterly or yearly. Month-based schedules keep the original day where possible and use the last day of shorter months. Bills do not automatically create payments.

For a bank statement, open **Transactions → Review a bank statement PDF**. Choose the currency, review the extracted dates and signed values, and select **Import reviewed rows**. Use CSV for scanned statements or layouts without reliable debit and credit indicators. For a receipt or invoice, use the chat attachment menu instead.

## 5. Settings

Use the sidebar in chat to open a tool. On small screens, open the menu at the top left. The chat header also links directly to Invoice Studio. Settings keeps the editor mounted while moving between sections. Leaving Settings discards unsaved edits.

| Address | What you can do |
| --- | --- |
| `/settings#profile` | Save income, location, goals, risk tolerance and currency. |
| `/settings#transactions` | Choose a bank CSV or paste rows. Review the text before importing. |
| `/settings#portfolio` | Add purchases, refresh prices and remove holdings. Additional purchases update weighted average cost. Aggregate valuation and profit require a common currency and a price for every holding. |
| `/settings#invoices` | Create, import and edit invoices. Export a PDF or CSV and download a sample PDF. |

The welcome screen offers editable prompts. Selecting a prompt fills in the composer and selects the specialist. Press Send to submit it. New chats start in Auto. Returning to a pending turn restores the specialist used for that prompt.

The [welcome illustration](../frontend/src/valley.webp) and DM Sans font ship with the app. See the [illustration notes](illustration.md) for the original prompt.

## 6. Authentication state

The frontend stores the JWT access token in browser `localStorage` under:

```text
finmate_token
```

Authenticated API requests send it as a bearer token.

## 7. Backend integration

The frontend communicates with the FastAPI backend through REST APIs.

Transaction CSV imports are represented by a persisted user-side chat attachment. The transaction import endpoint commits the transaction rows first; the chat then records the filename, imported/skipped counts, a bounded preview of the imported rows, and any sample errors through `POST /api/conversations/{session_id}/csv-imports`. The attachment is loaded again through the normal conversation history API after refresh.

The CSV attachment exposes an explicit Preview/Hide button for the first eight newly imported rows. The card reports exact-match duplicate rows skipped and explains when an identical CSV/mapping was already imported. Older CSV import events that were saved without preview metadata show a message explaining that the preview was not retained; the system does not try to fabricate rows from the current transaction table.

Conversation titles can be customized from the pencil icon on a chat in the sidebar. The title is persisted through `PATCH /api/conversations/{session_id}`.

Chat and Invoice Studio share the same CSV layout and optional download filename. The default filename uses the invoice number. Changing the filename leaves the printed invoice number unchanged.

The chat composer occupies its own flex-layout row at the bottom of the chat panel. The message thread scrolls independently in the remaining space, so the composer and transient feedback do not overlay the final message.

During local development, Vite proxies `/api` requests to the backend.

This keeps frontend and backend independently replaceable as long as the API contract is preserved.

## 8. UI data flow

```text
User action
   ↓
React page/component
   ↓
REST API
   ↓
FastAPI
   ↓
database / agent / service
   ↓
JSON response
   ↓
React state
   ↓
UI
```

## 9. Invoice integration

Use the paperclip in chat to upload a PDF, image or CSV. FinMate identifies invoice CSVs by their column names and sends bank CSVs to the transaction importer. Uploading an invoice creates a preview without starting a model reply or adding a transaction. Open the details for individual items, subtotal and taxes. Choose **Edit in Studio** to work on that specific invoice.

To create a new invoice, try “Create an invoice for Arjun for 2 keyboards at INR 1000 each with 18% GST”. Check the draft and choose **Download PDF**, **Download CSV** or **Edit in Studio**.

In the editor, quantity and rate calculate the line amount. Clear the rate to enter a manual amount. GST is an amount, separate from the items. Imported CGST and SGST appear as a breakdown of tax. Editing the aggregate replaces those components. Compare any changed total with the original before exporting. Dates such as `28/11/25` are converted for the date picker, with day first for ambiguous numeric dates.

For invoice workflows:

```text
Upload / chat request
       ↓
FastAPI invoice route/agent
       ↓
Structured invoice
       ↓
Frontend preview / Invoice Studio
       ↓
PDF or CSV export
```

An invoice imported from the chat composer is saved as a user-side message through `POST /api/conversations/{session_id}/invoice-imports`. The chat history displays the filename, extraction confidence, vendor/total when available, expandable line items, and any OCR/reconciliation warnings. The saved structured result and warning text survive conversation reloads; the original PDF/image bytes are not retained in chat history. The composer is disabled while parsing and saving, and a successful import is represented by the attachment bubble rather than a floating success line.

### Recording a purchase

Use **Save as expense** on a receipt you paid. Review the purchase date, category, amount including tax, and currency. **Confirm expense** saves one debit. FinMate warns if a debit with the same date, amount and currency already exists. Use **Save separate purchase** only for a different purchase. The receipt retains its original extraction, and its saved status appears after reopening the chat.

“How much have I spent on foods recently?” covers saved food, dining, grocery and related expenses in the last 30 days. The answer can also explain the latest receipt in this chat. Uploading a receipt alone leaves spending unchanged. For a receipt dated 28/11/25, ask “How much did I spend on food in November 2025?” after saving it. “How much have I spent in total?” also shows all-time spending if there are older expenses. Currencies stay separate.

## 10. Session renewal

An unverified user can resume verification from sign-in. Signing out clears local credentials and the pending invoice immediately. Session changes invalidate outstanding refresh results.

Authenticated requests use the shared `apiFetch` wrapper. If a protected request returns HTTP 401, the wrapper coordinates one refresh-token request, stores the rotated token pair, and retries the original request once. Concurrent requests in the same browser tab share the same refresh operation. Where the browser supports the Web Locks API, tabs also serialize refresh attempts and a waiting tab reuses the already-rotated access token. Invalid refresh tokens clear the local session; transient network failures do not immediately sign the user out.

Tokens are currently persisted in `localStorage`, which means a successful same-origin script injection could read them. This implementation detail remains a security trade-off; see [Security](security.md) for recommended future work.

## 11. Frontend documentation rule

Document behavior and API contracts here. Avoid copying backend implementation details into frontend documentation; link to the backend/agent documents instead.
