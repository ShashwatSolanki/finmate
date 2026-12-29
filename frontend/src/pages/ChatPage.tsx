import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { ArrowUp, ArrowUpRight, ChartPie, ChevronDown, FileText, Menu, PanelLeft, Sparkles, TrendingUp, Wallet, X } from "lucide-react";
import { jobRequest, monitor, pendingJobs, rememberJob, type Job } from "../lib/chatJobs";
import { Link, useLocation } from "react-router-dom";
import ChatComposerMenu from "../components/ChatComposerMenu";
import ChatSidebar from "../components/ChatSidebar";
import MessageMetadata from "../components/MessageMetadata";
import ReceiptExpense from "../components/ReceiptExpense";
import InvoiceExportActions from "../components/InvoiceExportActions";
import { rememberConversation, replaceTurn, sidebarConversations, type ChatTurn, type ChatTurns } from "../lib/chatTurns";
import { useAuth } from "../lib/auth";
import {
  apiFetch,
  authHeaders,
  cleanAssistantText,
  parseInvoiceWarnings,
  readApiError,
  type ChatMessage,
  type Conversation,
  type StructuredInvoice,
} from "../lib/api";

const STARTERS = [
  { title: "Plan a budget", icon: Wallet, agent: "budget_planner", prompt: "Help me plan a monthly budget based on my income and spending." },
  { title: "Review spending", icon: ChartPie, agent: "budget_planner", prompt: "Summarize my spending by category this month." },
  { title: "Check my portfolio", icon: TrendingUp, agent: "investment_analyser", prompt: "Show my portfolio and unrealized profit or loss." },
  { title: "Create an invoice", icon: FileText, agent: "invoice_generator", prompt: "Create an invoice for " },
];
const MAX_MESSAGE_LENGTH = 8000;
let tempMessageSequence = 0;

function nextTempMessageId(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  tempMessageSequence += 1;
  return `${prefix}-${Date.now()}-${tempMessageSequence}`;
}

const AGENTS = [
  { value: "", label: "Auto" },
  { value: "budget_planner", label: "Budget" },
  { value: "invoice_generator", label: "Invoice" },
  { value: "investment_analyser", label: "Investment" },
] as const;

function readImportedInvoice(metadata?: Record<string, string> | null): StructuredInvoice | null {
  if (metadata?.source !== "invoice_import" || !metadata.invoice_payload) return null;
  try {
    const parsed = JSON.parse(metadata.invoice_payload) as Partial<StructuredInvoice>;
    if (typeof parsed.currency !== "string" || !Array.isArray(parsed.line_items)) return null;
    return parsed as StructuredInvoice;
  } catch {
    return null;
  }
}

type ImportedTransactionPreview = {
  amount: string;
  currency: string;
  category: string | null;
  description: string | null;
  occurred_on: string;
};

type TransactionCsvAttachment = {
  filename: string;
  importedCount: number;
  skippedCount: number;
  duplicateRowsSkipped: number;
  alreadyImported: boolean;
  preview: ImportedTransactionPreview[];
  sampleErrors: string[];
};

function readTransactionCsvAttachment(metadata?: Record<string, string> | null): TransactionCsvAttachment | null {
  if (metadata?.source !== "transaction_csv_import") return null;

  let preview: ImportedTransactionPreview[] = [];
  let sampleErrors: string[] = [];
  try {
    const parsed: unknown = JSON.parse(metadata.preview || "[]");
    if (Array.isArray(parsed)) {
      preview = parsed
        .filter((row): row is Record<string, unknown> => !!row && typeof row === "object")
        .slice(0, 8)
        .map((row) => ({
          amount: String(row.amount ?? ""),
          currency: String(row.currency ?? ""),
          category: row.category == null ? null : String(row.category),
          description: row.description == null ? null : String(row.description),
          occurred_on: String(row.occurred_on ?? ""),
        }));
    }
  } catch {
    preview = [];
  }
  try {
    const parsed: unknown = JSON.parse(metadata.sample_errors || "[]");
    if (Array.isArray(parsed)) {
      sampleErrors = parsed.filter((value): value is string => typeof value === "string").slice(0, 10);
    }
  } catch {
    sampleErrors = [];
  }

  const importedCount = Number(metadata.imported_count || 0);
  const skippedCount = Number(metadata.skipped_count || 0);
  const duplicateRowsSkipped = Number(metadata.duplicate_rows_skipped || 0);
  return {
    filename: metadata.filename || "transactions.csv",
    importedCount: Number.isFinite(importedCount) ? importedCount : 0,
    skippedCount: Number.isFinite(skippedCount) ? skippedCount : 0,
    duplicateRowsSkipped: Number.isFinite(duplicateRowsSkipped) ? duplicateRowsSkipped : 0,
    alreadyImported: metadata.already_imported === "true",
    preview,
    sampleErrors,
  };
}

export default function ChatPage({ visible = true }: { visible?: boolean }) {
  const { token, user } = useAuth();
  const [collapsed, setCollapsed] = useState(false);
  const [historyBusy, setHistoryBusy] = useState(false);
  const [historyError, setHistoryError] = useState(false);
  const listVersion = useRef(0);
  const menuButton = useRef<HTMLButtonElement>(null);
  const activeRef = useRef<string | null>(null);
  const threadRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const messagesAbortRef = useRef<AbortController | null>(null);
  const shouldAutoScrollRef = useRef(true);

  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [agent, setAgent] = useState("");
  const [input, setInput] = useState("");
  const [turns, setTurns] = useState<ChatTurns>({});
  const [savingExpense, setSavingExpense] = useState(false);
  const [importBusy, setImportBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [expandedCsvImports, setExpandedCsvImports] = useState<Record<string, boolean>>({});

  const loading = !!activeSessionId && turns[activeSessionId]?.phase === "pending";
  const pending = activeSessionId ? turns[activeSessionId] : undefined;
  const jobKey = "finmate.pending." + user?.id;
  const location = useLocation();
  const busy = loading || importBusy || savingExpense || historyBusy || historyError;

  function updateTurn(id: string, turn?: ChatTurn, savedId = id) {
    setTurns(previous => replaceTurn(previous, id, turn, savedId));
  }

  const loadConversations = useCallback(async () => {
    if (!token) return;
    const version = ++listVersion.current;
    try {
      const res = await apiFetch("/api/conversations", { headers: authHeaders(token) });
      if (!res.ok) {
        setError(await readApiError(res, "Could not load your conversations."));
        return;
      }
      const data = (await res.json()) as Conversation[];
      if (version === listVersion.current) setConversations(data);
    } catch {
      setError("Could not load your conversations. Check your connection and try again.");
    }
  }, [token]);

  const loadMessages = useCallback(
    async (sessionId: string) => {
      if (!token) return;
      messagesAbortRef.current?.abort();
      const controller = new AbortController();
      messagesAbortRef.current = controller;
      setHistoryBusy(true);
      setHistoryError(false);

      try {
        const res = await apiFetch(`/api/conversations/${sessionId}/messages`, {
          headers: authHeaders(token),
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (!res.ok) {
          throw new Error(await readApiError(res, "Could not load this conversation."));
        }
        const data = (await res.json()) as ChatMessage[];
        if (controller.signal.aborted) return;
        setMessages(data);
        shouldAutoScrollRef.current = true;
      } catch (err) {
        if (controller.signal.aborted) return;
        setHistoryError(true);
        setError(
          err instanceof Error && err.name !== "AbortError"
            ? err.message
            : "Could not load this conversation.",
        );
      } finally {
        if (!controller.signal.aborted) setHistoryBusy(false);
      }
    },
    [token],
  );

  useEffect(() => {
    if (visible) void loadConversations();
    else setSidebarOpen(false);
  }, [loadConversations, visible]);

  useEffect(() => () => { messagesAbortRef.current?.abort(); }, []);

  useEffect(() => {
    if (!sidebarOpen) return;
    const main = threadRef.current?.closest("main");
    main?.setAttribute("inert", "");
    document.querySelector<HTMLButtonElement>(".mobile-close")?.focus();
    const close = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSidebarOpen(false);
    };
    const media = window.matchMedia("(min-width: 861px)");
    const resize = () => setSidebarOpen(false);
    media.addEventListener("change", resize);
    document.addEventListener("keydown", close);
    return () => {
      main?.removeAttribute("inert");
      document.removeEventListener("keydown", close);
      media.removeEventListener("change", resize);
      menuButton.current?.focus();
    };
  }, [sidebarOpen]);

  useEffect(() => {
    const el = composerRef.current;
    if (!visible || !el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [input, visible]);

  useEffect(() => {
    if (!visible || !shouldAutoScrollRef.current) return;
    const el = threadRef.current;
    if (!el) return;
    // Scroll only the message pane. scrollIntoView() can bubble scrolling to
    // the page/root and make the fixed chat header appear to disappear.
    const target = location.hash && document.getElementById(location.hash.slice(1));
    if (target && el.contains(target)) {
      el.scrollTop += target.getBoundingClientRect().top - el.getBoundingClientRect().top - 10;
      shouldAutoScrollRef.current = false;
    } else el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages, loading, visible, location.hash]);

  function handleThreadScroll() {
    const el = threadRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    shouldAutoScrollRef.current = distanceFromBottom < 96;
  }

  async function startNewChat() {
    if (!token) return;
    messagesAbortRef.current?.abort();
    activeRef.current = null;
    setHistoryBusy(false);
    setHistoryError(false);
    setActiveSessionId(null);
    setAgent("");
    setMessages([]);
    setInput("");
    setError(null);
    setStatus(null);
    shouldAutoScrollRef.current = true;
  }

  async function selectConversation(id: string) {
    if (id === activeRef.current && !historyError) return;
    messagesAbortRef.current?.abort();
    const turn = turns[id];
    const sessionId = turn?.phase === "failed" && id.startsWith("local-") ? null : id;
    activeRef.current = sessionId;
    setActiveSessionId(sessionId);
    setAgent(turn?.agent ?? "");
    setMessages(turn?.messages ?? []);
    setInput(turn?.draft ?? "");
    setError(turn?.error ?? null);
    setStatus(null);
    setHistoryError(false);
    if (turn) {
      setHistoryBusy(false);
      if (turn.phase !== "pending") updateTurn(id);
    } else {
      void loadMessages(id);
    }
    shouldAutoScrollRef.current = true;
  }

  async function deleteConversation(id: string) {
    if (!token) return;
    setError(null);
    setStatus(null);
    try {
      const response = await apiFetch(`/api/conversations/${id}`, {
        method: "DELETE",
        headers: authHeaders(token),
      });
      if (!response.ok) {
        throw new Error(await readApiError(response, "Could not delete this chat."));
      }
      updateTurn(id);
      if (activeRef.current === id) void startNewChat();
      await loadConversations();
      setStatus("Chat deleted.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete this chat.");
    }
  }

  async function renameConversation(id: string, title: string): Promise<boolean> {
    if (!token) return false;
    const cleanedTitle = title.trim();
    if (!cleanedTitle) return false;
    setError(null);
    try {
      const response = await apiFetch(`/api/conversations/${id}`, {
        method: "PATCH",
        headers: authHeaders(token),
        body: JSON.stringify({ title: cleanedTitle }),
      });
      if (!response.ok) throw new Error(await readApiError(response, "Could not rename chat."));
      await loadConversations();
      setStatus("Chat renamed.");
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not rename chat.");
      return false;
    }
  }

  function onSend(e: FormEvent) {
    e.preventDefault();
    void send(input.trim());
  }

  async function send(prompt: string, selected = agent) {
    if (!token || !prompt || busy) return;

    // A first turn receives its permanent session ID only after the server saves it.
    const id = activeSessionId ?? nextTempMessageId("local");
    const preview = prompt.replace(/\s+/g, " ");
    const turn: ChatTurn = {
      title: conversations.find(c => c.id === id)?.title ?? (preview.length > 60 ? preview.slice(0, 60) + "…" : preview),
      agent: selected,
      phase: "pending",
      messages: [...messages, {
        id: nextTempMessageId("user"),
        role: "user",
        content: prompt,
        agent: null,
        created_at: new Date().toISOString(),
      }],
    };
    activeRef.current = id;
    setActiveSessionId(id);
    updateTurn(id, turn);
    setMessages(turn.messages);
    setInput("");
    setError(null);
    setStatus(null);
    shouldAutoScrollRef.current = true;

    await track(id, turn);
  }

  async function track(id: string, turn: ChatTurn, existing?: Job) {
    if (!token) return;
    const messages = turn.messages.slice(0, -1);
    const prompt = turn.messages[turn.messages.length - 1].content;
    const activeSessionId = id.startsWith("local-") ? null : id;
    let jobId = existing?.id;
    try {
      const job = existing ?? await jobRequest(token, "", {
        message: prompt, agent: turn.agent || undefined, session_id: activeSessionId ?? undefined
      });
      jobId = job.id;
      rememberJob(jobKey, job.id, true);
      const data = await monitor(token, job, progress => updateTurn(id, {
        ...turn, stage: progress.stage, jobId: job.id, preview: progress.draft
      }));
      const savedId = data.session_id;
      if (!savedId) throw new Error("The server didn't return a chat ID. Check your history before retrying.");
      const completed: ChatTurn = {
        ...turn,
        phase: "ready",
        messages: [...turn.messages, {
          id: data.message_id ?? nextTempMessageId("assistant"),
          role: "assistant",
          content: cleanAssistantText(data.reply) || data.reply,
          agent: data.agent,
          metadata: data.metadata ?? null,
          created_at: new Date().toISOString(),
        }],
      };
      setConversations(previous => rememberConversation(previous, savedId, completed));
      if (activeRef.current === id) {
        activeRef.current = savedId;
        setActiveSessionId(savedId);
        setMessages(completed.messages);
        updateTurn(id);
        requestAnimationFrame(() => {
          if (activeRef.current === savedId) composerRef.current?.focus();
        });
      } else {
        updateTurn(id, completed, savedId);
      }
      void loadConversations();
    } catch (err) {
      const message = err instanceof Error ? err.message : "Send failed";
      if (activeRef.current === id) {
        updateTurn(id);
        activeRef.current = activeSessionId;
        setActiveSessionId(activeSessionId);
        setMessages(messages);
        setInput(prompt);
        setError(message);
      } else {
        updateTurn(id, { ...turn, phase: "failed", messages, draft: prompt, error: message });
      }
    } finally {
      if (jobId) rememberJob(jobKey, jobId, false);
    }
  }

  const tracking = useRef(new Set<string>());
  useEffect(() => {
    if (!token || !user) return;
    for (const key of pendingJobs(jobKey).reverse()) {
      if (tracking.current.has(key)) continue;
      tracking.current.add(key);
      void (async () => {
        const job = await jobRequest(token, key);
        const {message, session_id, agent} = job.request;
        const id = session_id || "local-" + key;
        if (job.result?.session_id) {
          rememberJob(jobKey, key, false);
          if (!activeRef.current) void selectConversation(job.result.session_id);
          void loadConversations();
          return;
        }
        let history: ChatMessage[] = [];
        if (session_id) {
          const res = await apiFetch("/api/conversations/" + session_id + "/messages", {headers: authHeaders(token)});
          if (!res.ok) throw new Error("Could not recover chat history.");
          history = await res.json();
          const latest = await jobRequest(token, key);
          if (latest.result) {
            rememberJob(jobKey, key, false);
            if (!activeRef.current || activeRef.current === id) void loadMessages(id);
            if (!activeRef.current) { activeRef.current = id; setActiveSessionId(id); }
            return;
          }
        }
        const turn: ChatTurn = { title: message.slice(0,60), phase: "pending", agent: agent || "",
          messages: [...history, {id: nextTempMessageId("user"), role: "user", content: message, agent: null, created_at: new Date().toISOString()}] };
        if (!activeRef.current || activeRef.current === id) {
          messagesAbortRef.current?.abort();
          setHistoryBusy(false);
          activeRef.current = id;
          setActiveSessionId(id);
          setAgent(turn.agent);
          setMessages(turn.messages);
        }
        await track(id, turn, job);
      })().catch(err => {
        rememberJob(jobKey, key, false);
        setError(err.message);
      });
    }
  }, [jobKey, !!token]);

  useEffect(() => {
    const session = new URLSearchParams(location.search).get("session");
    if (visible && session && /^[a-f0-9-]{36}$/.test(session)) {
      shouldAutoScrollRef.current = true;
      if (session === activeRef.current && !turns[session]) void loadMessages(session);
      else void selectConversation(session);
    }
  }, [visible, location.key]);

  async function rate(m: ChatMessage, vote: string) {
    const rating = m.metadata?.rating === vote ? "clear" : vote;
    try {
      const res = await apiFetch("/api/chat/messages/" + m.id + "/feedback?rating=" + rating,
        {method:"PATCH", headers:authHeaders(token)});
      if (!res.ok) throw new Error("Could not save feedback.");
      setMessages(items => items.map(item => item.id === m.id ? {...item, metadata:{...item.metadata, rating:rating === "clear" ? "" : rating}} : item));
    } catch { setError("Could not save feedback."); }
  }

  async function onInvoiceImported(
    invoice: StructuredInvoice,
    source: string,
    sourceType: string,
    confidence: string,
    warnings: string[],
  ) {
    if (!token) throw new Error("Please sign in again before saving this invoice.");

    let sessionId = activeSessionId;
    let createdSessionId: string | null = null;
    if (!sessionId) {
      const createRes = await apiFetch("/api/conversations", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({ title: `Invoice: ${source}`.slice(0, 200) }),
      });
      if (!createRes.ok) throw new Error(await readApiError(createRes, "Could not create a conversation."));
      const created = (await createRes.json()) as Conversation;
      sessionId = created.id;
      createdSessionId = created.id;
    }

    let savedMessage: ChatMessage;
    try {
      const res = await apiFetch(`/api/conversations/${sessionId}/invoice-imports`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({
          filename: source,
          source_type: sourceType,
          confidence,
          invoice,
          warnings,
        }),
      });
      if (!res.ok) throw new Error(await readApiError(res, "Could not save the invoice attachment."));
      savedMessage = (await res.json()) as ChatMessage;
    } catch (err) {
      // Do not leave an empty sidebar conversation behind if saving a first
      // attachment fails before any user turn exists.
      if (createdSessionId) {
        await apiFetch(`/api/conversations/${createdSessionId}`, {
          method: "DELETE",
          headers: authHeaders(token),
        }).catch(() => undefined);
      }
      throw err;
    }

    setMessages((previous) => [...previous, savedMessage]);
    activeRef.current = sessionId;
    setActiveSessionId(sessionId);
    shouldAutoScrollRef.current = true;
    // The attachment is already saved; a failed sidebar refresh must not undo
    // or falsely report failure for the persisted conversation event.
    void loadConversations().catch(() => undefined);
  }

  async function onTransactionsImported(
    rows: ImportedTransactionPreview[],
    source: string,
    importedCount: number,
    skippedCount: number,
    duplicateRowsSkipped: number,
    alreadyImported: boolean,
    sampleErrors: string[],
  ) {
    if (!token) throw new Error("Please sign in again before saving the CSV import.");
    let sessionId = activeSessionId;
    let createdSessionId: string | null = null;

    if (!sessionId) {
      const createRes = await apiFetch("/api/conversations", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({ title: `CSV import: ${source}`.slice(0, 200) }),
      });
      if (!createRes.ok) throw new Error(await readApiError(createRes, "Could not create a conversation."));
      const created = (await createRes.json()) as Conversation;
      sessionId = created.id;
      createdSessionId = created.id;
    }

    let savedMessage: ChatMessage;
    try {
      const res = await apiFetch(`/api/conversations/${sessionId}/csv-imports`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({
          filename: source,
          imported_count: importedCount,
          skipped_count: skippedCount,
          duplicate_rows_skipped: duplicateRowsSkipped,
          already_imported: alreadyImported,
          preview: rows.slice(0, 8).map((row) => ({
            amount: String(row.amount),
            currency: row.currency,
            category: row.category,
            description: row.description,
            occurred_on: row.occurred_on,
          })),
          sample_errors: sampleErrors.slice(0, 10),
        }),
      });
      if (!res.ok) throw new Error(await readApiError(res, "Could not save the CSV attachment."));
      savedMessage = (await res.json()) as ChatMessage;
    } catch (err) {
      if (createdSessionId) {
        await apiFetch(`/api/conversations/${createdSessionId}`, {
          method: "DELETE",
          headers: authHeaders(token),
        }).catch(() => undefined);
      }
      throw err;
    }

    setMessages((previous) => [...previous, savedMessage]);
    activeRef.current = sessionId;
    setActiveSessionId(sessionId);
    shouldAutoScrollRef.current = true;
    void loadConversations().catch(() => undefined);
  }

  const empty = !activeSessionId && !messages.length && !loading;
  const sidebarChats = sidebarConversations(conversations, turns);
  const title = sidebarChats.find(c => c.id === activeSessionId)?.title;
  const name = user?.display_name?.trim().split(/\s+/)[0];
  return (
    <div className={`app-shell ${sidebarOpen ? "sidebar-open" : ""} ${collapsed ? "collapsed" : ""}`}>
      <ChatSidebar
        onClose={() => setSidebarOpen(false)}
        importing={importBusy || savingExpense}
        conversations={sidebarChats}
        activeId={activeSessionId}
        onSelect={(id) => {
          void selectConversation(id);
          setSidebarOpen(false);
        }}
        onNewChat={() => {
          void startNewChat();
          setSidebarOpen(false);
        }}
        onDelete={deleteConversation}
        onRename={renameConversation}
      />

      <main className={`chat-main ${empty ? "is-empty" : ""}`}>
        <header className="chat-header">
          <div className="chat-header-left">
            <button ref={menuButton} type="button" className="sidebar-toggle" aria-label="Open conversations" aria-expanded={sidebarOpen} aria-controls="chat-sidebar" onClick={() => setSidebarOpen(true)}><Menu/></button>
            <button type="button" className="collapse-button" aria-label={collapsed ? "Show sidebar" : "Hide sidebar"} aria-expanded={!collapsed} aria-controls="chat-sidebar" onClick={() => setCollapsed(!collapsed)}><PanelLeft/></button>
            <h2>{title || (activeSessionId ? "Conversation" : "New chat")}</h2>
          </div>
          <Link className="studio-link" to="/settings#invoices"><FileText/>Invoice Studio</Link>
        </header>

        <div className="chat-thread" ref={threadRef} onScroll={handleThreadScroll} aria-label="Conversation">
          {empty && <div className="chat-empty">
            <h1>{name ? `Hello, ${name}.` : "Hello there."}<br/><em>How can I help?</em></h1>
          </div>}
          {historyBusy && <p className="muted" role="status">Loading conversation…</p>}
          {historyError && activeSessionId && <button className="btn-secondary" onClick={() => void selectConversation(activeSessionId)}>Try again</button>}
          {messages.map((m, i) => {
            const importedInvoice = m.role === "user" ? readImportedInvoice(m.metadata) : null;
            const invoiceWarnings = importedInvoice ? parseInvoiceWarnings(m.metadata?.warnings) : [];
            const importedCsv = m.role === "user" ? readTransactionCsvAttachment(m.metadata) : null;
            return (
              <div id={m.id} key={m.id} className={`bubble-row ${m.role}`}>
                <div className={`bubble ${m.role} ${importedCsv || importedInvoice ? "attachment" : ""}`}>
                  {m.role === "assistant" && m.agent && (
                    <span className="agent-badge">{m.agent.replace(/_/g, " ")}</span>
                  )}
                  {importedInvoice && (
                    <div className="invoice-attachment-card">
                      <div className="invoice-attachment-header">
                        <span className="invoice-attachment-icon" aria-hidden="true"><FileText/></span>
                        <div className="invoice-attachment-file">
                          <strong>{m.metadata?.filename || "Invoice file"}</strong>
                          <small>
                            {(m.metadata?.source_type || "invoice").toUpperCase()} invoice ·{" "}
                            {m.metadata?.confidence || "unknown"} confidence
                          </small>
                        </div>
                      </div>
                      <div className="invoice-attachment-summary">
                        <span>
                          {importedInvoice.line_items.length} line item
                          {importedInvoice.line_items.length === 1 ? "" : "s"}
                        </span>
                        {importedInvoice.vendor_name && <span>{importedInvoice.vendor_name}</span>}
                        {importedInvoice.total !== null && (
                          <strong>Total: {importedInvoice.total} {importedInvoice.currency}</strong>
                        )}
                      </div>
                      {invoiceWarnings.length > 0 && (
                        <div className="invoice-attachment-warnings" role="note">
                          <strong>Review extraction</strong>
                          <ul>
                            {invoiceWarnings.map((warning, index) => (
                              <li key={`${warning}-${index}`}>{warning}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      <details className="invoice-attachment-details">
                        <summary>View extracted details</summary>
                        {(importedInvoice.invoice_number || importedInvoice.invoice_date || importedInvoice.bill_to) && (
                          <div className="invoice-attachment-fields">
                            {importedInvoice.invoice_number && <span>Invoice #{importedInvoice.invoice_number}</span>}
                            {importedInvoice.invoice_date && <span>Date: {importedInvoice.invoice_date}</span>}
                            {importedInvoice.bill_to && <span>Bill to: {importedInvoice.bill_to}</span>}
                          </div>
                        )}
                        <ul>
                          {importedInvoice.line_items.map((item, index) => (
                            <li key={`${item.description}-${index}`}>
                              <span>{item.description}</span>
                              <strong>{item.amount} {importedInvoice.currency}</strong>
                            </li>
                          ))}
                        </ul>
                        <div className="invoice-attachment-totals">
                          {importedInvoice.subtotal !== null && (
                            <span>Subtotal: {importedInvoice.subtotal} {importedInvoice.currency}</span>
                          )}
                          {importedInvoice.tax_breakdown?.map((component, index) => (
                            <span key={`${component.label}-${index}`}>
                              {component.label}: {component.amount} {importedInvoice.currency}
                            </span>
                          ))}
                          {importedInvoice.tax !== null && (
                            <span>
                              {importedInvoice.tax_breakdown?.length ? "Total tax" : "Tax"}: {importedInvoice.tax} {importedInvoice.currency}
                            </span>
                          )}
                        </div>
                      </details>
                      {activeSessionId && (
                        <ReceiptExpense
                          sessionId={activeSessionId}
                          message={m}
                          invoice={importedInvoice}
                          disabled={busy}
                          onBusy={setSavingExpense}
                          onSaved={saved => setMessages(previous => previous.map(row => row.id === saved.id ? saved : row))}
                        />
                      )}
                    </div>
                  )}
                  {importedCsv && (
                    <div className="csv-attachment-card">
                      <div className="invoice-attachment-header">
                        <span className="invoice-attachment-icon" aria-hidden="true"><FileText/></span>
                        <div className="invoice-attachment-file">
                          <strong>{importedCsv.filename}</strong>
                          <small>Transaction CSV · {importedCsv.importedCount > 0 ? "Saved to history" : "No new transactions"}</small>
                        </div>
                      </div>
                      <div className="csv-attachment-summary">
                        {importedCsv.alreadyImported ? (
                          <strong>Already imported · no new rows added</strong>
                        ) : (
                          <>
                            <strong>{importedCsv.importedCount} imported</strong>
                            {importedCsv.skippedCount > 0 && <span>{importedCsv.skippedCount} skipped</span>}
                            {importedCsv.duplicateRowsSkipped > 0 && (
                              <span>{importedCsv.duplicateRowsSkipped} exact-match duplicates skipped</span>
                            )}
                          </>
                        )}
                      </div>
                      {importedCsv.preview.length > 0 ? (
                        <div className="csv-attachment-details">
                          <button
                            type="button"
                            className="csv-preview-toggle"
                            aria-expanded={Boolean(expandedCsvImports[m.id])}
                            aria-controls={`csv-preview-${m.id}`}
                            onClick={() =>
                              setExpandedCsvImports((previous) => ({
                                ...previous,
                                [m.id]: !previous[m.id],
                              }))
                            }
                          >
                            <span aria-hidden="true">{expandedCsvImports[m.id] ? "▾" : "▸"}</span>
                            {expandedCsvImports[m.id]
                              ? "Hide imported transactions"
                              : `Preview imported transactions (${importedCsv.preview.length})`}
                          </button>
                          <ul
                            id={`csv-preview-${m.id}`}
                            className="csv-attachment-preview-list"
                            hidden={!expandedCsvImports[m.id]}
                          >
                              {importedCsv.preview.map((row, index) => (
                                <li key={`${row.occurred_on}-${row.description || row.category || "transaction"}-${index}`}>
                                  <span className="csv-attachment-row-label">
                                    <strong>{row.description || row.category || "Transaction"}</strong>
                                    <small>
                                      {row.occurred_on}{row.category && row.description ? ` · ${row.category}` : ""}
                                    </small>
                                  </span>
                                  <strong>{row.amount} {row.currency}</strong>
                                </li>
                              ))}
                              {importedCsv.importedCount > importedCsv.preview.length && (
                                <li className="csv-attachment-more">
                                  <span>Showing the first {importedCsv.preview.length} of {importedCsv.importedCount} imported rows.</span>
                                </li>
                              )}
                          </ul>
                        </div>
                      ) : (
                        <p className="csv-attachment-no-preview">
                          {importedCsv.alreadyImported
                            ? "This exact CSV and column mapping was already processed. No transactions were added again."
                            : importedCsv.duplicateRowsSkipped > 0
                              ? "The matching transaction rows were already in your account, so no additional copies were added."
                              : "The import was saved, but this record has no stored transaction preview."}
                        </p>
                      )}
                      {importedCsv.sampleErrors.length > 0 && !importedCsv.alreadyImported && (
                        <div className="csv-attachment-errors" role="note">
                          <strong>{importedCsv.duplicateRowsSkipped > 0 ? "Duplicate rows skipped" : "Rows skipped / import notes"}</strong>
                          <ul>
                            {importedCsv.sampleErrors.slice(0, 3).map((item, index) => (
                              <li key={`${item}-${index}`}>{item}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      <p className="csv-attachment-caption">{m.content}</p>
                    </div>
                  )}
                  {!importedCsv && !importedInvoice && <p>{m.content}</p>}
                  {(m.role === "assistant" || importedInvoice) && m.metadata?.invoice_payload && <InvoiceExportActions metadata={m.metadata} />}
                  {m.role === "assistant" && m.metadata && (
                    <><SpendingChart metadata={m.metadata}/><MessageMetadata metadata={m.metadata} /></>
                  )}
                  {!importedCsv && !importedInvoice && <div className="reply-actions">
                    {m.role === "user" ? <button disabled={busy} onClick={() => {setInput(m.content); composerRef.current?.focus();}}>Edit & resend</button> :
                      <>
                        {["up","down"].map(v => <button key={v} aria-pressed={m.metadata?.rating === v} onClick={() => void rate(m,v)}>{v === "up" ? "Helpful" : "Needs work"}</button>)}
                        {messages[i-1]?.role === "user" && !messages[i-1]?.metadata?.source &&
                          <button disabled={busy} onClick={() => void send(messages[i-1].content, m.agent ?? "")}>Regenerate</button>}
                        {i === messages.length-1 && m.metadata?.period_start &&
                          ["transaction_aggregate", "transaction_aggregate_no_match", "deterministic_spending_report"].includes(m.metadata.source) &&
                          ["Last month", "Break it down", "In total"].map(q =>
                          <button disabled={busy} key={q} onClick={() => void send(q, "budget_planner")}>{q}</button>)}
                      </>}
                  </div>}
                </div>
              </div>
            );
          })}

          {loading && (
            <div className="bubble-row assistant">
              <div className="bubble assistant" role="status">
                <strong>{pending?.stage || "Sending…"}</strong>
                {pending?.preview && <details><summary>Unverified draft</summary><p>{pending.preview}</p></details>}
                {pending?.jobId && <button className="stop-reply" onClick={() => token && void jobRequest(token, pending.jobId, undefined, true).catch(() => setError("Could not stop reply."))}>Stop</button>}
              </div>
            </div>
          )}
        </div>

        <div className="composer-area">
        {(error || status || importBusy) && (
          <div className="chat-feedback">
            {importBusy ? <p role="status">Processing file…</p> : <button type="button" aria-label="Dismiss" onClick={() => {setError(null);setStatus(null);}}><X/></button>}
            {status && <p className="chat-status" role="status">{status}</p>}
            {error && <p className="chat-error" role="alert">{error}</p>}
          </div>
        )}

        <form className="chat-composer" onSubmit={onSend}>
          <div className="composer-controls">
          <ChatComposerMenu
            disabled={busy}
            activeSessionId={activeSessionId}
            messages={messages}
            onImportStatus={setStatus}
            onImportError={setError}
            onBusyChange={setImportBusy}
            onInvoiceImported={onInvoiceImported}
            onTransactionsImported={onTransactionsImported}
          />
          <label className="agent-control">
            <Sparkles/>
            <select value={agent} onChange={e => setAgent(e.target.value)} aria-label="Agent">
              {AGENTS.map(a => <option key={a.value} value={a.value}>{a.value ? a.label : "Auto"}</option>)}
            </select>
            <ChevronDown/>
          </label>
          </div>
          <textarea
            ref={composerRef}
            disabled={busy}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask FinMate about your finances…"
            rows={1}
            maxLength={MAX_MESSAGE_LENGTH}
            aria-label="Message FinMate"
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void onSend(e);
              }
            }}
          />
          <button type="submit" className="btn-primary" aria-label="Send message" disabled={busy || !input.trim()}>
            <ArrowUp/>
          </button>
        </form>
        {empty && <div className="starters">
          {STARTERS.map(({title, icon: Icon, agent, prompt}) =>
            <button type="button" key={agent+title} disabled={busy} onClick={() => {
              setAgent(agent);
              setInput(prompt);
              composerRef.current?.focus();
            }}><Icon/><span>{title}</span><ArrowUpRight/></button>)}
        </div>}
        </div>
      </main>
      {sidebarOpen && (
        <button
          type="button"
          className="sidebar-backdrop"
          aria-label="Close conversations"
          onClick={() => setSidebarOpen(false)}
        />
      )}
    </div>
  );
}

function SpendingChart({metadata}: {metadata: Record<string,string>}) {
  if (!metadata.chart) return null;
  let rows: [string,string,string][];
  try { rows = JSON.parse(metadata.chart); } catch { return null; }
  if (!Array.isArray(rows) || rows.length < 2 || !rows.every(r => Array.isArray(r) && Number.isFinite(+r[2]))) return null;
  return <details className="spend-chart" open><summary>Spending by category</summary>
    {rows.map(([code, name, amount],i) => <div key={i}>
      <span>{name} · {code} {amount}</span>
      <progress value={+amount} max={Math.max(...rows.filter(r => r[0] === code).map(r => +r[2]),1)}/>
    </div>)}
  </details>;
}
