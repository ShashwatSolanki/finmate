import AuthLayout from "../components/AuthLayout";
import { apiFetch, errorDetail } from "../lib/api";
import { FormEvent, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../lib/auth";
import { PASSWORD_RULE_TEXT, validatePassword } from "../lib/password";

type RegisterResponse = {
  access_token: string;
  refresh_token?: string;
  is_verified?: boolean;
  requires_verification?: boolean;
  verification_code_preview?: string | null;
};

export default function RegisterPage() {
  const { setToken } = useAuth();
  const navigate = useNavigate();

  const verificationEmail = useLocation().state?.verifyEmail;
  const [step, setStep] = useState<"register" | "verify">(verificationEmail ? "verify" : "register");
  const [email, setEmail] = useState<string>(verificationEmail || "");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [verificationCode, setVerificationCode] = useState("");
  const [codePreview, setCodePreview] = useState<string | null>(null);

  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function onRegisterSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setInfo(null);

    const passwordProblem = validatePassword(password);
    if (passwordProblem) {
      setError(passwordProblem);
      return;
    }

    setLoading(true);
    try {
      const res = await apiFetch("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: email.trim().toLowerCase(),
          password,
          display_name: displayName || undefined,
        }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errorDetail(errData, "Registration failed"));
      }
      const data = (await res.json()) as RegisterResponse;

      if (data.is_verified && data.access_token) {
        setToken(data.access_token, data.refresh_token);
        navigate("/chat");
        return;
      }

      setPassword("");
      if (data.verification_code_preview) {
        setCodePreview(data.verification_code_preview);
      }
      setStep("verify");
      setInfo(`We have sent a verification code to ${email.trim().toLowerCase()}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Registration failed");
    } finally {
      setLoading(false);
    }
  }

  async function onVerifySubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setInfo(null);
    setLoading(true);
    try {
      const res = await apiFetch("/api/auth/verify-email", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: email.trim().toLowerCase(),
          code: verificationCode.trim(),
        }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errorDetail(errData, "Verification failed"));
      }
      const data = (await res.json()) as RegisterResponse;
      if (!data.access_token) {
        throw new Error("Verification completed, but no session token was returned. Please sign in.");
      }
      setToken(data.access_token, data.refresh_token);
      navigate("/chat");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Invalid or expired code");
    } finally {
      setLoading(false);
    }
  }

  async function onResendCode() {
    setError(null);
    setInfo(null);
    setLoading(true);
    try {
      const res = await apiFetch("/api/auth/resend-verification", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: email.trim().toLowerCase() }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errorDetail(errData, "Failed to resend code"));
      }
      const data = (await res.json()) as { verification_code_preview?: string | null };
      setCodePreview(data.verification_code_preview ?? null);
      setInfo(data.verification_code_preview ? "Use the new demo code below." : "Check your inbox for a new code.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to resend code");
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthLayout>
        <div className="auth-brand">
          {step === "register" ? (
            <>
              <h1>Create account</h1>
              <p className="muted">Start your personal finance assistant</p>
            </>
          ) : (
            <>
              <h1>Verify your email</h1>
              <p className="muted">Enter the code for {email}.</p>
            </>
          )}
        </div>

        {error && <p className="error-text" role="alert">{error}</p>}
        {info && <p className="status-text" role="status">{info}</p>}

        {step === "register" ? (
          <form onSubmit={onRegisterSubmit} className="auth-form">
            <label htmlFor="email">Email</label>
            <input
              id="email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              placeholder="you@example.com"
              required
            />
            <label htmlFor="password">Password</label>
            <input
              id="password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="new-password"
              placeholder="At least 8 characters"
              required
              minLength={8}
              maxLength={128}
              aria-describedby="password-rule"
            />
            <small id="password-rule" className="muted">{PASSWORD_RULE_TEXT}</small>
            <label htmlFor="displayName">Display name (optional)</label>
            <input
              id="displayName"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              autoComplete="name"
              placeholder="How should FinMate call you?"
            />
            <button type="submit" className="btn-primary" disabled={loading} style={{ marginTop: "1.25rem" }}>
              {loading ? "Creating account…" : "Create account"}
            </button>
            <p className="auth-switch">
              Already have an account? <Link to="/login">Sign in</Link>
            </p>
          </form>
        ) : (
          <form onSubmit={onVerifySubmit} className="auth-form">
            {codePreview && (
              <div
                style={{
                  background: "#f0fdf4",
                  border: "1px solid #bbf7d0",
                  borderRadius: "8px",
                  padding: "0.6rem 0.8rem",
                  fontSize: "0.85rem",
                  color: "#166534",
                  marginBottom: "0.75rem",
                }}
              >
                <strong>Demo Mode Code:</strong> {codePreview}
              </div>
            )}
            <label htmlFor="verificationCode">Verification Code</label>
            <input
              id="verificationCode"
              type="text"
              value={verificationCode}
              onChange={(e) => setVerificationCode(e.target.value)}
              placeholder="6-digit code"
              autoComplete="one-time-code"
              inputMode="numeric"
              pattern="[0-9]{4,16}"
              maxLength={16}
              required
              autoFocus
            />

            <button type="submit" className="btn-primary" disabled={loading} style={{ marginTop: "1.25rem" }}>
              {loading ? "Verifying…" : "Verify Email"}
            </button>

            <div style={{ display: "flex", gap: "8px", marginTop: "0.75rem" }}>
              <button
                type="button"
                className="btn-secondary"
                onClick={onResendCode}
                disabled={loading}
              >
                Resend code
              </button>
            </div>

            <p className="auth-switch" style={{ marginTop: "1.25rem" }}>
              <button
                type="button"
                className="btn-ghost"
                onClick={() => {
                  setStep("register");
                  setCodePreview(null);
                  setVerificationCode("");
                  setError(null);
                  setInfo(null);
                }}
                style={{ textAlign: "center", cursor: "pointer", color: "var(--teal)" }}
              >
                ← Back to registration
              </button>
            </p>
          </form>
        )}
    </AuthLayout>
  );
}
