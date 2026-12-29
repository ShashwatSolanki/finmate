import { FormEvent, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowLeftRight, ChartNoAxesCombined, FileText, UserRound } from "lucide-react";
import Brand from "../components/Brand";
import { FinanceNav } from "./FinancePage";
import { validateTransactionCsv } from "../lib/imports";
import { Link, useLocation } from "react-router-dom";
import { useAuth } from "../lib/auth";
import {
  apiFetch,
  authHeaders,
  downloadBlob,
  readApiError,
  type OnboardingProfile,
} from "../lib/api";
import InvoiceImportPanel from "../components/InvoiceImportPanel";

const sections = [
  { id: "profile", title: "Financial profile", icon: UserRound },
  { id: "transactions", title: "Transactions", icon: ArrowLeftRight },
  { id: "portfolio", title: "Portfolio", icon: ChartNoAxesCombined },
  { id: "invoices", title: "Invoice Studio", icon: FileText },
];

export default function SettingsPage() {
  const { hash, pathname } = useLocation();
  const view = pathname === "/portfolio" ? "portfolio" : sections.find(section => "#" + section.id === hash)?.id ?? "profile";
  const { token } = useAuth();
  const [onboardIncome, setOnboardIncome] = useState("");
  const [onboardLocation, setOnboardLocation] = useState("");
  const [onboardGoals, setOnboardGoals] = useState("");
  const [onboardRisk, setOnboardRisk] = useState("moderate");
  const [onboardCurrency, setOnboardCurrency] = useState("INR");
  const [csvText, setCsvText] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [deletingSymbol, setDeletingSymbol] = useState<string | null>(null);
  const [holdings, setHoldings] = useState<Array<{
    id: string;
    symbol: string;
    quantity: string;
    average_cost: string;
    currency: string;
    last_price?: string | null;
    market_value?: string | null;
    unrealized_profit?: string | null;
    unrealized_profit_pct?: string | null;
  }>>([]);
  const [holdingSymbol, setHoldingSymbol] = useState("");
  const [holdingQuantity, setHoldingQuantity] = useState("");
  const [holdingCost, setHoldingCost] = useState("");
  const [holdingCurrency, setHoldingCurrency] = useState("INR");
  const profileEdited = useRef(false);
  const portfolioRequest = useRef(0);

  const loadProfile = useCallback(async () => {
    if (!token) return;
    try {
      const res = await apiFetch("/api/users/onboarding/profile", { headers: authHeaders(token) });
      if (!res.ok) {
        setError(await readApiError(res, "Could not load your financial profile."));
        return;
      }
      const data = (await res.json()) as OnboardingProfile;
      if (!data.saved || profileEdited.current) return;
      if (data.monthly_income != null) setOnboardIncome(String(data.monthly_income));
      if (data.location) setOnboardLocation(data.location);
      if (data.goals.length) setOnboardGoals(data.goals.join(", "));
      if (data.risk_tolerance) setOnboardRisk(data.risk_tolerance);
      if (data.currency) setOnboardCurrency(data.currency);
    } catch {
      setError("Could not load your financial profile. Check your connection and try again.");
    }
  }, [token]);

  useEffect(() => {
    if (view === "profile" && !profileEdited.current) void loadProfile();
  }, [loadProfile, view]);

  async function loadPortfolio(): Promise<boolean> {
    if (!token) return false;
    const request = ++portfolioRequest.current;
    try {
      const res = await apiFetch("/api/portfolio/summary", { headers: authHeaders(token) });
      if (request !== portfolioRequest.current) return false;
      if (!res.ok) {
        setError(await readApiError(res, "Could not load your portfolio."));
        return false;
      }
      const data = await res.json();
      if (request !== portfolioRequest.current) return false;
      setHoldings(data);
      return true;
    } catch {
      if (request === portfolioRequest.current) setError("Could not load your portfolio. Check your connection and try again.");
      return false;
    }
  }

  useLayoutEffect(() => {
    window.scrollTo(0, 0);
    setError(null);
    setStatus(null);
  }, [view]);

  useEffect(() => {
    if (view === "portfolio") void loadPortfolio();
    return () => { portfolioRequest.current++; };
  }, [token, view]);

  async function refreshPortfolio() {
    setError(null);
    setStatus(null);
    setLoading(true);
    try {
      if (await loadPortfolio()) setStatus("Portfolio prices refreshed.");
    } finally {
      setLoading(false);
    }
  }

  async function addHolding(e: FormEvent) {
    e.preventDefault();
    if (!token) return;
    setError(null);
    setStatus(null);
    setLoading(true);
    try {
      const res = await apiFetch("/api/portfolio/holdings", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({
          symbol: holdingSymbol.trim().toUpperCase(),
          quantity: Number(holdingQuantity),
          average_cost: Number(holdingCost),
          currency: holdingCurrency.trim().toUpperCase(),
        }),
      });
      if (!res.ok) throw new Error(await readApiError(res, "Could not save holding."));
      await loadPortfolio();
      setHoldingSymbol("");
      setHoldingQuantity("");
      setHoldingCost("");
      setStatus("Portfolio holding saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save holding");
    } finally {
      setLoading(false);
    }
  }

  async function deleteHolding(symbol: string) {
    if (!token || !window.confirm(`Remove all units of ${symbol} from your portfolio?`)) return;
    setError(null);
    setStatus(null);
    setDeletingSymbol(symbol);
    try {
      const res = await apiFetch(`/api/portfolio/holdings/${encodeURIComponent(symbol)}`, {
        method: "DELETE",
        headers: authHeaders(token),
      });
      if (!res.ok) throw new Error(await readApiError(res, "Could not remove holding."));
      await loadPortfolio();
      setStatus(`${symbol} removed from portfolio.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove holding.");
    } finally {
      setDeletingSymbol(null);
    }
  }

  async function saveOnboarding(e: FormEvent) {
    e.preventDefault();
    if (!token) return;
    setError(null);
    setStatus(null);

    const incomeNum = Number(onboardIncome);
    if (!onboardIncome.trim() || isNaN(incomeNum) || incomeNum <= 0) {
      setError("Please enter a valid monthly income greater than 0.");
      return;
    }

    if (!onboardLocation || onboardLocation.trim().length < 2) {
      setError("Please enter a valid location (at least 2 characters).");
      return;
    }

    setLoading(true);
    try {
      const goals = onboardGoals
        .split(",")
        .map((g) => g.trim())
        .filter(Boolean);
      const res = await apiFetch("/api/users/onboarding", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({
          monthly_income: incomeNum,
          location: onboardLocation.trim(),
          goals,
          risk_tolerance: onboardRisk,
          currency: onboardCurrency.trim().toUpperCase(),
        }),
      });
      if (!res.ok) {
        throw new Error(await readApiError(res, "Could not save financial profile."));
      }
      setStatus("Financial profile saved. FinMate will use this in chat context.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed");
    } finally {
      setLoading(false);
    }
  }

  async function importCsv() {
    if (!token) return;
    setError(null);
    setStatus(null);
    setLoading(true);
    try {
      validateTransactionCsv(csvText);
      const res = await apiFetch("/api/transactions/import/csv", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({ csv_text: csvText }),
      });
      if (!res.ok) throw new Error(await readApiError(res, "Import failed"));
      const data = (await res.json()) as {
        imported_count: number;
        skipped_count: number;
        already_imported?: boolean;
        duplicate_rows_skipped?: number;
        sample_errors?: string[];
      };
      if (data.already_imported || (!data.imported_count && data.duplicate_rows_skipped)) {
        setStatus("These transactions are already in your account. No new rows were added.");
        return;
      }
      if (!data.imported_count) {
        throw new Error(data.sample_errors?.[0] || "No transactions found. Check the dates and amounts.");
      }
      setStatus(
        `Imported ${data.imported_count} rows, skipped ${data.skipped_count}.` +
          (data.sample_errors?.length ? ` Errors: ${data.sample_errors.slice(0, 2).join("; ")}` : ""),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import failed");
    } finally {
      setLoading(false);
    }
  }

  async function downloadSamplePdf() {
    if (!token) return;
    setError(null);
    try {
      const res = await apiFetch("/api/invoices/pdf", {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({
          line_items: [
            { description: "Consulting", amount: "150.00" },
            { description: "Hosting", amount: "29.99" },
          ],
          currency: "USD",
        }),
      });
      if (!res.ok) throw new Error(await readApiError(res, "PDF generation failed"));
      downloadBlob(await res.blob(), "invoice-sample.pdf");
    } catch (err) {
      setError(err instanceof Error ? err.message : "PDF failed");
    }
  }

  const standalone = pathname === "/portfolio";
  return (
    <div className={standalone ? "finance" : "settings-page"}>
      {standalone ? <FinanceNav/> : <aside className="settings-nav">
        <Link to="/chat"><Brand/></Link>
        <Link to="/chat" className="back-link"><ArrowLeft/> Back to chat</Link>
        <h1>Settings</h1>
        <nav className="tools" aria-label="Settings">
          {sections.map(({ id, title, icon: Icon }) =>
            <Link key={id} to={"/settings#" + id} aria-current={view === id ? "page" : undefined}><Icon/>{title}</Link>)}
        </nav>
      </aside>}
      <main className={standalone ? undefined : "settings-content"}>
      {standalone && <header><h1>Portfolio</h1></header>}

      {(status || error) && (
        <div className="settings-feedback">
          {status && <p className="status-text" role="status" aria-live="polite">{status}</p>}
          {error && <p className="error-text" role="alert">{error}</p>}
        </div>
      )}

      <div className={standalone ? undefined : "settings-grid"}>
        <section hidden={view !== "profile"} className="settings-card">
          <h2>Financial profile</h2>
          <p className="muted">Used by budget and investment agents for personalized advice.</p>
          <form onSubmit={saveOnboarding} className="settings-form" onChange={() => { profileEdited.current = true; }}>
            <label htmlFor="income">Monthly income</label>
            <input
              id="income"
              type="number"
              min="1"
              step="any"
              value={onboardIncome}
              onChange={(e) => setOnboardIncome(e.target.value)}
              placeholder="e.g. 50000"
              required
            />
            <label htmlFor="location">Location</label>
            <input
              id="location"
              value={onboardLocation}
              onChange={(e) => setOnboardLocation(e.target.value)}
              placeholder="e.g. Bengaluru, India"
              required
            />
            <label htmlFor="goals">Goals (comma separated)</label>
            <input
              id="goals"
              value={onboardGoals}
              onChange={(e) => setOnboardGoals(e.target.value)}
              placeholder="e.g. Emergency fund, retirement, travel"
            />
            <label htmlFor="risk">Risk tolerance</label>
            <select id="risk" value={onboardRisk} onChange={(e) => setOnboardRisk(e.target.value)}>
              <option value="conservative">Conservative</option>
              <option value="moderate">Moderate</option>
              <option value="aggressive">Aggressive</option>
            </select>
            <label htmlFor="currency">Currency</label>
            <input id="currency" required pattern="[a-zA-Z]{3}" maxLength={3} value={onboardCurrency} onChange={(e) => setOnboardCurrency(e.target.value)} />
            <button type="submit" className="btn-primary" disabled={loading}>
              Save profile
            </button>
          </form>
        </section>

        <section hidden={view !== "transactions"} className="settings-card">
          <h2>Import transactions</h2>
          <p className="muted">Choose a bank CSV or paste rows below. Check the preview before importing.</p>
          <label htmlFor="csv-file">Transaction file</label>
          <input type="file" id="csv-file" accept=".csv,text/csv" disabled={loading} onChange={async e => {
            const file = e.target.files?.[0];
            if (!file) return;
            setCsvText("");
            setStatus(null);
            setError(null);
            setLoading(true);
            try {
              if (file.size > 1_200_000) throw new Error("Split the bank CSV into files under 300,000 characters.");
              setCsvText(await file.text());
            } catch (err) {
              setError(err instanceof Error ? err.message : "Could not read the CSV.");
            } finally {
              setLoading(false);
            }
          }}/>
          <label htmlFor="csv-text">CSV preview</label>
          <textarea
            id="csv-text"
            aria-label="Transactions CSV"
            value={csvText}
            onChange={(e) => setCsvText(e.target.value)}
            placeholder={"occurred_on,amount,category,description,currency\n2026-04-01,-1200,Rent,April rent,INR"}
            rows={8}
          />
          <button type="button" className="btn-primary" onClick={importCsv} disabled={loading || !csvText.trim()}>
            Import CSV
          </button>
        </section>

        <section hidden={view !== "portfolio"} className="settings-card">
          <h2>{standalone ? "Holdings" : "Investment portfolio"}</h2>
          <p className="muted">
            Store your holdings here. FinMate uses quantity and average cost to calculate unrealized P/L from live prices.
          </p>
          <div className="portfolio-toolbar">
            <p className="muted">Buying more of a ticker updates its average cost.</p>
            <button type="button" className="btn-secondary" onClick={() => void refreshPortfolio()} disabled={loading}>
              Refresh prices
            </button>
          </div>
          <form onSubmit={addHolding} className="settings-form">
            <label htmlFor="holding-symbol">Ticker</label>
            <input
              id="holding-symbol"
              value={holdingSymbol}
              onChange={(e) => setHoldingSymbol(e.target.value)}
              placeholder="RELIANCE.NS"
              required
            />
            <label htmlFor="holding-quantity">Quantity</label>
            <input
              id="holding-quantity"
              type="number"
              min="0.00000001"
              step="any"
              value={holdingQuantity}
              onChange={(e) => setHoldingQuantity(e.target.value)}
              placeholder="10"
              required
            />
            <label htmlFor="holding-cost">Average cost per unit</label>
            <input
              id="holding-cost"
              type="number"
              min="0.0001"
              step="0.0001"
              value={holdingCost}
              onChange={(e) => setHoldingCost(e.target.value)}
              placeholder="1450"
              required
            />
            <label htmlFor="holding-currency">Currency</label>
            <input
              id="holding-currency"
              value={holdingCurrency}
              onChange={(e) => setHoldingCurrency(e.target.value)}
              placeholder="INR"
              required
            />
            <button type="submit" className="btn-primary" disabled={loading}>
              Add purchase
            </button>
          </form>

          {holdings.length > 0 && (() => {
            const currencies = [...new Set(holdings.map((h) => h.currency.toUpperCase()))];
            const sameCurrency = currencies.length === 1;
            const currency = currencies[0] ?? "";
            const invested = holdings.reduce((sum, h) => sum + Number(h.average_cost) * Number(h.quantity), 0);
            const current = holdings.reduce((sum, h) => sum + (h.market_value != null ? Number(h.market_value) : 0), 0);
            const profit = holdings.reduce((sum, h) => sum + (h.unrealized_profit != null ? Number(h.unrealized_profit) : 0), 0);
            const valued = holdings.filter((h) => h.market_value != null).length;
            return (
              <>
                <div className="portfolio-summary">
                  <div><span>Invested</span><strong>{sameCurrency ? invested.toFixed(2) + " " + currency : "Mixed currencies"}</strong></div>
                  <div><span>Current value</span><strong>{sameCurrency && valued === holdings.length ? current.toFixed(2) + " " + currency : sameCurrency ? "—" : "Mixed currencies"}</strong></div>
                  <div><span>Unrealized P/L</span><strong>{sameCurrency && valued === holdings.length ? (profit >= 0 ? "+" : "") + profit.toFixed(2) + " " + currency : sameCurrency ? "—" : "Mixed currencies"}</strong></div>
                  <div><span>Holdings valued</span><strong>{valued}/{holdings.length}</strong></div>
                </div>
                <div className="portfolio-list">
                  {holdings.map((holding) => (
                    <div className="portfolio-row" key={holding.id}>
                      <div>
                        <strong>{holding.symbol}</strong>
                        <span>{holding.quantity} × {holding.average_cost} {holding.currency}</span>
                      </div>
                      <div className="portfolio-values">
                        <span>Price: {holding.last_price ?? "—"}</span>
                        <span>Value: {holding.market_value ?? "—"}</span>
                        <span>
                          P/L: {holding.unrealized_profit ?? "—"}
                          {holding.unrealized_profit_pct != null ? " (" + Number(holding.unrealized_profit_pct).toFixed(2) + "%)" : ""}
                        </span>
                      </div>
                      <button
                        type="button"
                        className="btn-ghost portfolio-remove"
                        onClick={() => void deleteHolding(holding.symbol)}
                        disabled={deletingSymbol === holding.symbol}
                      >
                        {deletingSymbol === holding.symbol ? "Removing…" : "Remove"}
                      </button>
                    </div>
                  ))}
                </div>
              </>
            );
          })()}
        </section>

        {!standalone && <div hidden={view !== "invoices"}>
        <InvoiceImportPanel active={view === "invoices"} onStatus={setStatus} onError={setError} />

        <section className="settings-card">
          <h2>Quick sample PDF</h2>
          <p className="muted">Preview the PDF layout with two example items.</p>
          <button type="button" className="btn-secondary" onClick={downloadSamplePdf} disabled={loading}>
            Download sample PDF
          </button>
        </section>
        </div>}
      </div>
      </main>
    </div>
  );
}
