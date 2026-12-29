import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { apiFetch, authHeaders, readStoredAuthValue, writeStoredAuthValue } from "../lib/api";
import { Pin, Moon, Sun, LayoutDashboard, Target, Receipt, ArrowLeftRight, Check, ChartNoAxesCombined, FileText, LogOut, MessageSquare, Pencil, Plus, Search, Settings, Trash2, X } from "lucide-react";
import Brand from "./Brand";
import type { ChatTurn } from "../lib/chatTurns";
import { useAuth } from "../lib/auth";

type Props = {
  conversations: { id: string; title: string; phase?: ChatTurn["phase"] }[];
  activeId: string | null;
  onSelect: (id: string) => void;
  onNewChat: () => void;
  onDelete: (id: string) => Promise<void>;
  onRename: (id: string, title: string) => Promise<boolean>;
  onClose: () => void;
  importing: boolean;
};

export default function ChatSidebar({
  conversations,
  activeId,
  onSelect,
  onNewChat,
  onDelete,
  onRename,
  onClose,
  importing,
}: Props) {
  const { logout, user, token } = useAuth();
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<string[]>([]);
  const [dark, setDark] = useState(document.documentElement.dataset.theme === "dark");
  const pinKey = "finmate.pins." + user?.id;
  const [pins, setPins] = useState(() => (readStoredAuthValue(pinKey) || "").split(",").filter(Boolean));
  useEffect(() => {
    setPins((readStoredAuthValue(pinKey) || "").split(",").filter(Boolean));
  }, [pinKey]);
  useEffect(() => {
    setMatches([]);
    if (query.trim().length < 2) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const res = await apiFetch("/api/finance/search?q=" + encodeURIComponent(query.trim()), {headers:authHeaders(token), signal:controller.signal});
        if (res.ok && !controller.signal.aborted) setMatches(await res.json());
      } catch { /* Local title search remains available. */ }
    },300);
    return () => { clearTimeout(timer); controller.abort(); };
  },[query, token]);
  const visible = conversations.filter(c => matches.includes(c.id) || c.title.toLowerCase().includes(query.trim().toLowerCase()))
    .sort((a,b) => Number(pins.includes(b.id)) - Number(pins.includes(a.id)));
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [deletingId, setDeletingId] = useState<string | null>(null);

  function startRename(id: string, title: string) {
    setEditingId(id);
    setDraftTitle(title);
  }

  async function submitRename(event: FormEvent, id: string) {
    event.preventDefault();
    const title = draftTitle.trim();
    if (!title) return;
    if (await onRename(id, title)) setEditingId(null);
  }

  async function handleDelete(id: string, title: string) {
    if (!window.confirm(`Delete "${title}"? This cannot be undone.`)) return;
    setDeletingId(id);
    try {
      await onDelete(id);
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <aside className="sidebar" id="chat-sidebar" aria-label="Workspace">
      <div className="sidebar-header">
        <div className="sidebar-brand">
          <Brand />
          <button type="button" className="mobile-close" aria-label="Close sidebar" onClick={onClose}><X/></button>
        </div>
        <button type="button" className="btn-new-chat" disabled={importing} onClick={() => {setQuery(""); onNewChat();}}>
          <Plus/> New chat
        </button>
        <nav className="tools" aria-label="Finance tools">
          <Link to="/dashboard"><LayoutDashboard/>Dashboard</Link>
          <Link to="/plans"><Target/>Budgets & goals</Link>
          <Link to="/receipts"><Receipt/>Receipts</Link>
          <Link to="/transactions"><ArrowLeftRight/>Transactions</Link>
          <Link to="/portfolio"><ChartNoAxesCombined/>Portfolio</Link>
          <Link to="/settings#invoices"><FileText/>Invoice Studio</Link>
        </nav>
      </div>

      <div className="sidebar-section-label">Recent chats</div>
      {conversations.length > 0 && <div className="search">
        <Search/><input type="search" aria-label="Search chats" placeholder="Search chats" value={query} onChange={e => setQuery(e.target.value)}/>
      </div>}
      <nav className="conversation-list" aria-label="Recent chats">
        {!visible.length && (
          <p className="sidebar-empty">{query ? "No matching chats" : "Your conversations will appear here."}</p>
        )}
        {visible.map((c) => (
          <div key={c.id} className={`conversation-item ${activeId === c.id ? "active" : ""}`}>
            {editingId === c.id ? (
              <form className="conversation-rename-form" onSubmit={(event) => void submitRename(event, c.id)}>
                <input
                  autoFocus
                  aria-label="Custom chat name"
                  value={draftTitle}
                  maxLength={200}
                  onChange={(event) => setDraftTitle(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Escape") setEditingId(null);
                  }}
                />
                <button type="submit" className="conversation-rename-save" title="Save chat name" aria-label="Save chat name">
                  <Check/>
                </button>
                <button type="button" className="conversation-rename-cancel" title="Cancel rename" aria-label="Cancel rename" onClick={() => setEditingId(null)}>
                  <X/>
                </button>
              </form>
            ) : (
              <>
                <button type="button" disabled={importing} className="conversation-btn" aria-current={activeId === c.id} onClick={() => onSelect(c.id)}>
                  {pins.includes(c.id) ? <Pin/> : <MessageSquare/>}
                  <span>{c.title}
                    {c.phase && <small className={`turn-status ${c.phase}`}>
                      {{ pending: "Replying…", ready: "Reply ready", failed: "Send failed · Review draft" }[c.phase]}
                    </small>}
                  </span>
                </button>
                {!c.id.startsWith("local-") && <button className="conversation-rename" aria-label={pins.includes(c.id) ? "Unpin chat" : "Pin chat"} aria-pressed={pins.includes(c.id)} onClick={() => {
                  const next = pins.includes(c.id) ? pins.filter(id => id !== c.id) : [...pins,c.id];
                  writeStoredAuthValue(pinKey,next.join(","));
                  setPins(next);
                }}><Pin/></button>}
                <button
                  type="button"
                  disabled={c.phase === "pending" || c.id.startsWith("local-")}
                  className="conversation-rename"
                  title="Rename chat"
                  aria-label={`Rename chat ${c.title}`}
                  onClick={() => startRename(c.id, c.title)}
                >
                  <Pencil/>
                </button>
                <button
                  type="button"
                  className="conversation-delete"
                  title="Delete chat"
                  aria-label={`Delete chat ${c.title}`}
                  disabled={importing || deletingId === c.id || c.phase === "pending" || c.id.startsWith("local-")}
                  onClick={() => void handleDelete(c.id, c.title)}
                >
                  {deletingId === c.id ? "…" : <Trash2/>}
                </button>
              </>
            )}
          </div>
        ))}
      </nav>

      <div className="sidebar-footer">
        <button className="sidebar-link" onClick={() => {
          const theme = dark ? "light" : "dark";
          writeStoredAuthValue("finmate.theme",theme);
          document.documentElement.dataset.theme = theme;
          setDark(!dark);
        }}>{dark ? <Sun/> : <Moon/>}{dark ? "Light" : "Dark"} mode</button>
        <Link to="/settings" className="sidebar-link">
          <Settings/> Settings
        </Link>
        <div className="account">
          <span className="avatar">{(user?.display_name || user?.email || "F").charAt(0).toUpperCase()}</span>
          <div><strong>{user?.display_name || user?.email?.split("@")[0] || "My account"}</strong><small>{user?.email}</small></div>
          <button type="button" aria-label="Log out" title="Log out" onClick={logout}><LogOut/></button>
        </div>
      </div>
    </aside>
  );
}
