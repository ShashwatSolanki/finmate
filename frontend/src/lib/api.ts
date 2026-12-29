export const TOKEN_KEY = "finmate_token";

export function normalizeApiBase(configured: string | undefined): string {
  const base = (configured ?? "").trim();
  if (!base) return "";
  const withProtocol = /^https?:\/\//i.test(base)
    ? base
    : /^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?(?:\/|$)/i.test(base)
      ? "http://" + base
      : "https://" + base;
  return withProtocol.replace(/\/+$/, "");
}

export const API_BASE_URL = normalizeApiBase(import.meta.env.VITE_API_BASE_URL as string | undefined);

export function apiUrl(path: string): string {
  return API_BASE_URL + (path.startsWith("/") ? path : "/" + path);
}

export const REFRESH_TOKEN_KEY = "finmate_refresh_token";
export const AUTH_REFRESHED_EVENT = "finmate:auth-refreshed";
export const AUTH_EXPIRED_EVENT = "finmate:auth-expired";
export const PENDING_INVOICE_KEY = "finmate_pending_invoice";
// Stable across token rotation, replaced on sign-in. A delayed request must
// never be replayed with the credentials of another signed-in account.
export const SESSION_KEY = "finmate_session";

type TokenPair = {
  access_token: string;
  refresh_token: string;
};

let refreshPromise: Promise<string | null> | null = null;

export function readStoredAuthValue(key: string): string | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function writeStoredAuthValue(key: string, value: string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(key, value);
  } catch {
    // Storage may be blocked; the current request can still use the returned token.
  }
}

export function removeStoredAuthValue(key: string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.removeItem(key);
  } catch {
    // Ignore storage restrictions.
  }
}

export function clearStoredAuth(): void {
  removeStoredAuthValue(SESSION_KEY);
  removeStoredAuthValue(TOKEN_KEY);
  removeStoredAuthValue(REFRESH_TOKEN_KEY);
  clearPendingInvoice();
}

export function dispatchAuthEvent(name: string): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(name));
}

export function storePendingInvoice(invoice: unknown): void {
  try {
    if (typeof sessionStorage !== "undefined") {
      sessionStorage.setItem(PENDING_INVOICE_KEY, JSON.stringify(invoice));
    }
  } catch {
    // Session storage can be blocked or full; the chat import still succeeds.
  }
}

export function takePendingInvoice<T>(): T | null {
  try {
    if (typeof sessionStorage === "undefined") return null;
    const raw = sessionStorage.getItem(PENDING_INVOICE_KEY);
    if (!raw) return null;
    sessionStorage.removeItem(PENDING_INVOICE_KEY);
    return JSON.parse(raw) as T;
  } catch {
    clearPendingInvoice();
    return null;
  }
}

export function clearPendingInvoice(): void {
  try {
    if (typeof sessionStorage !== "undefined") sessionStorage.removeItem(PENDING_INVOICE_KEY);
  } catch {
    // Ignore storage restrictions.
  }
}

export function errorDetail(data: unknown, fallback: string): string {
  if (data && typeof data === "object") {
    const detail = (data as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) return detail;
    if (Array.isArray(detail)) {
      const parts = detail
        .map((item) => {
          if (item && typeof item === "object" && typeof (item as { msg?: unknown }).msg === "string") {
            return (item as { msg: string }).msg;
          }
          return typeof item === "string" ? item : JSON.stringify(item);
        })
        .filter((part): part is string => Boolean(part && part.trim()));
      if (parts.length) return parts.join(". ");
    }
  }
  return fallback;
}

export function errorDetailFromText(raw: string, fallback: string): string {
  const text = (raw || "").trim();
  if (!text) return fallback;
  try {
    return errorDetail(JSON.parse(text), text);
  } catch {
    return text;
  }
}

export async function readApiError(response: Response, fallback: string): Promise<string> {
  const text = await response.text().catch(() => "");
  return errorDetailFromText(text, fallback);
}

async function refreshAccessToken(): Promise<string | null> {
  const refreshToken = readStoredAuthValue(REFRESH_TOKEN_KEY);
  if (!refreshToken) {
    clearStoredAuth();
    dispatchAuthEvent(AUTH_EXPIRED_EVENT);
    return null;
  }

  let response: Response;
  try {
    response = await fetch(apiUrl("/api/auth/refresh"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
  } catch {
    // A transient network failure must not sign the user out.
    return null;
  }

  if (readStoredAuthValue(REFRESH_TOKEN_KEY) !== refreshToken) return null;
  if (!response.ok) {
    if ([400, 401, 403, 422].includes(response.status)) {
      clearStoredAuth();
      dispatchAuthEvent(AUTH_EXPIRED_EVENT);
    }
    return null;
  }

  let tokens: Partial<TokenPair>;
  try {
    tokens = (await response.json()) as Partial<TokenPair>;
  } catch {
    if (readStoredAuthValue(REFRESH_TOKEN_KEY) !== refreshToken) return null;
    clearStoredAuth();
    dispatchAuthEvent(AUTH_EXPIRED_EVENT);
    return null;
  }

  if (readStoredAuthValue(REFRESH_TOKEN_KEY) !== refreshToken) return null;
  if (typeof tokens.access_token !== "string" || !tokens.access_token ||
      typeof tokens.refresh_token !== "string" || !tokens.refresh_token) {
    clearStoredAuth();
    dispatchAuthEvent(AUTH_EXPIRED_EVENT);
    return null;
  }

  writeStoredAuthValue(TOKEN_KEY, tokens.access_token);
  writeStoredAuthValue(REFRESH_TOKEN_KEY, tokens.refresh_token);
  dispatchAuthEvent(AUTH_REFRESHED_EVENT);
  return tokens.access_token;
}

function refreshAccessTokenSingleFlight(staleAccessToken: string | null, session: string | null): Promise<string | null> {
  if (!refreshPromise) {
    const refreshWithCrossTabLock = async (): Promise<string | null> => {
      // Coordinate refreshes across browser tabs when the Web Locks API is available.
      // A waiting tab reuses the token already rotated by the tab that held the lock.
      if (typeof navigator !== "undefined" && navigator.locks?.request) {
        return navigator.locks.request("finmate-auth-refresh", async () => {
          if (readStoredAuthValue(SESSION_KEY) !== session) return null;
          const latestAccessToken = readStoredAuthValue(TOKEN_KEY);
          if (latestAccessToken && latestAccessToken !== staleAccessToken) {
            // Another tab rotated the pair while this request waited. Tell the
            // current tab's React auth provider to pick up the new values too.
            dispatchAuthEvent(AUTH_REFRESHED_EVENT);
            return latestAccessToken;
          }
          return refreshAccessToken();
        });
      }
      return refreshAccessToken();
    };

    refreshPromise = refreshWithCrossTabLock().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

/** Fetch an API endpoint and rotate the stored token pair once after an authenticated 401. */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const url = apiUrl(path);
  const initialHeaders = new Headers(init.headers);
  const hasAuthorization = initialHeaders.has("Authorization");
  const storedAccessToken = readStoredAuthValue(TOKEN_KEY);
  const session = readStoredAuthValue(SESSION_KEY);
  if (hasAuthorization && storedAccessToken) {
    initialHeaders.set("Authorization", "Bearer " + storedAccessToken);
  }

  const response = await fetch(url, { ...init, headers: initialHeaders });
  if (response.status !== 401 || !hasAuthorization) return response;

  if (readStoredAuthValue(SESSION_KEY) !== session) return response;
  const refreshedAccessToken = await refreshAccessTokenSingleFlight(storedAccessToken, session);
  if (!refreshedAccessToken || readStoredAuthValue(SESSION_KEY) !== session) return response;

  const retryHeaders = new Headers(init.headers);
  retryHeaders.set("Authorization", "Bearer " + refreshedAccessToken);
  return fetch(url, { ...init, headers: retryHeaders });
}

export type ChatResponse = {
  message_id?: string;
  agent: string;
  reply: string;
  planned_steps: string[];
  metadata?: Record<string, string>;
  session_id?: string;
};

export type Conversation = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
};

export type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  agent: string | null;
  metadata?: Record<string, string> | null;
  created_at: string;
};

export type OnboardingProfile = {
  saved: boolean;
  monthly_income: number | null;
  location: string | null;
  goals: string[];
  risk_tolerance: string | null;
  currency: string | null;
  profile_summary: string;
};

export type ParsedLineItem = {
  description: string;
  quantity: number | null;
  unit_price: string | null;
  amount: string;
};

export type StructuredInvoice = {
  invoice_number: string | null;
  invoice_date: string | null;
  due_date: string | null;
  vendor_name: string | null;
  bill_to: string | null;
  currency: string;
  line_items: ParsedLineItem[];
  subtotal: string | null;
  tax: string | null;
  tax_breakdown?: { label: string; amount: string }[];
  total: string | null;
  notes: string | null;
};

export type ParseInvoiceResult = {
  source_type: string;
  filename: string;
  confidence: string;
  extracted_text_preview: string;
  invoice: StructuredInvoice;
  warnings: string[];
};

export function parseInvoiceWarnings(raw?: string | null): string[] {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is string => typeof item === "string").slice(0, 10);
  } catch {
    return [];
  }
}

export function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Revoking synchronously can cancel the download in some browsers.
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

export function authHeadersMultipart(token: string | null): HeadersInit {
  const h: Record<string, string> = {};
  if (token) h.Authorization = `Bearer ${token}`;
  return h;
}

export function authHeaders(token: string | null): HeadersInit {
  const h: Record<string, string> = { "Content-Type": "application/json" };
  if (token) h.Authorization = `Bearer ${token}`;
  return h;
}

export function cleanAssistantText(raw: string): string {
  const lines = raw.replace(/\r/g, "").split("\n");
  const visible: string[] = [];
  let blankPending = false;

  for (const line of lines) {
    const t = line.trim();
    if (!t) {
      if (visible.length > 0) blankPending = true;
      continue;
    }
    if (/^\[AGENT:\s*[A-Z_]+\]$/i.test(t)) continue;
    if (t.startsWith("{") && t.endsWith("}")) {
      try {
        JSON.parse(t);
        continue;
      } catch {
        // Keep malformed JSON-like prose. Only valid metadata JSON is removed.
      }
    }

    if (blankPending && visible.length > 0) visible.push("");
    visible.push(t);
    blankPending = false;
  }

  return visible.join("\n").trim();
}
