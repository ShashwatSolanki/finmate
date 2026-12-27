import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import {
  AUTH_EXPIRED_EVENT,
  AUTH_REFRESHED_EVENT,
  apiFetch,
  apiUrl,
  authHeaders,
  clearStoredAuth,
  clearPendingInvoice,
  SESSION_KEY,
  readStoredAuthValue,
  REFRESH_TOKEN_KEY,
  removeStoredAuthValue,
  TOKEN_KEY,
  writeStoredAuthValue,
} from "./api";

type AuthStatus = "loading" | "authenticated" | "anonymous";

type AuthContextValue = {
  user: { id: string; display_name?: string; email: string } | null;
  token: string | null;
  refreshToken: string | null;
  status: AuthStatus;
  setToken: (token: string | null, refreshToken?: string | null) => void;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthContextValue["user"]>(null);
  const [token, setTokenState] = useState<string | null>(() => readStoredAuthValue(TOKEN_KEY));
  const [refreshToken, setRefreshTokenState] = useState<string | null>(() =>
    readStoredAuthValue(REFRESH_TOKEN_KEY),
  );
  const [status, setStatus] = useState<AuthStatus>(() =>
    readStoredAuthValue(TOKEN_KEY) ? "loading" : "anonymous",
  );

  useEffect(() => {
    const handleRefresh = () => {
      setTokenState(readStoredAuthValue(TOKEN_KEY));
      setRefreshTokenState(readStoredAuthValue(REFRESH_TOKEN_KEY));
    };
    const handleExpired = () => {
      setUser(null);
      setTokenState(null);
      setRefreshTokenState(null);
      setStatus("anonymous");
    };
    const handleStorage = (event: StorageEvent) => {
      if (event.key === SESSION_KEY || event.key === null) clearPendingInvoice();
      if (event.key !== null && event.key !== TOKEN_KEY && event.key !== REFRESH_TOKEN_KEY) return;
      const nextToken = readStoredAuthValue(TOKEN_KEY);
      if (event.key !== REFRESH_TOKEN_KEY) {
        setUser(null);
        if (nextToken) setStatus("loading");
      }
      setTokenState(nextToken);
      setRefreshTokenState(readStoredAuthValue(REFRESH_TOKEN_KEY));
      if (!nextToken) setStatus("anonymous");
    };

    window.addEventListener(AUTH_REFRESHED_EVENT, handleRefresh);
    window.addEventListener(AUTH_EXPIRED_EVENT, handleExpired);
    window.addEventListener("storage", handleStorage);
    return () => {
      window.removeEventListener(AUTH_REFRESHED_EVENT, handleRefresh);
      window.removeEventListener(AUTH_EXPIRED_EVENT, handleExpired);
      window.removeEventListener("storage", handleStorage);
    };
  }, []);

  // Verify a persisted token once before routes render protected content. A
  // transient network error keeps the token so an offline blip does not sign
  // the user out; an explicit 401/403 clears invalid or unverified sessions.
  useEffect(() => {
    if (!token) {
      setUser(null);
      setStatus("anonymous");
      return;
    }

    let active = true;
    apiFetch("/api/users/me", { headers: authHeaders(token) })
      .then(async (response) => {
        if (!active) return;
        if (response.ok) {
          const profile = await response.json();
          if (!active) return;
          setUser(profile);
          setStatus("authenticated");
          return;
        }
        if (response.status === 401 || response.status === 403) {
          if (readStoredAuthValue(TOKEN_KEY) !== token) return;
          if (response.status === 401 && readStoredAuthValue(REFRESH_TOKEN_KEY)) {
            // The token pair survives transient refresh failures. Allow retry.
            setStatus("authenticated");
            return;
          }
          clearStoredAuth();
          setTokenState(null);
          setRefreshTokenState(null);
          setStatus("anonymous");
          return;
        }
        setStatus("authenticated");
      })
      .catch(() => {
        if (active) setStatus("authenticated");
      });

    return () => {
      active = false;
    };
  }, [token]);

  const setToken = useCallback((value: string | null, rfValue?: string | null) => {
    if (value) {
      clearPendingInvoice();
      writeStoredAuthValue(SESSION_KEY, crypto.randomUUID?.() ?? String(Date.now()));
      writeStoredAuthValue(TOKEN_KEY, value);
      setTokenState(value);
      setStatus("loading");
      if (rfValue !== undefined) {
        if (rfValue) writeStoredAuthValue(REFRESH_TOKEN_KEY, rfValue);
        else removeStoredAuthValue(REFRESH_TOKEN_KEY);
        setRefreshTokenState(rfValue);
      }
      return;
    }

    clearStoredAuth();
    setTokenState(null);
    setRefreshTokenState(null);
    setStatus("anonymous");
  }, []);

  const logout = useCallback(async () => {
    const currentRf = readStoredAuthValue(REFRESH_TOKEN_KEY);
    clearStoredAuth();
    setUser(null);
    setTokenState(null);
    setRefreshTokenState(null);
    setStatus("anonymous");
    if (currentRf) {
      try {
        await fetch(apiUrl("/api/auth/logout"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: currentRf }),
        });
      } catch {
        // Local credentials were already cleared before the network request.
      }
    }
  }, []);

  const value = useMemo(
    () => ({ user, token, refreshToken, status, setToken, logout }),
    [user, token, refreshToken, status, setToken, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
