import { useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../../app/AuthContext";
import { api, ApiError } from "../../api/client";
import { AuthShell } from "../../components/AuthShell";

const demoAccounts = [
  { email: "student@opencs.local", label: "Student" },
  { email: "instructor@opencs.local", label: "Instructor" },
  { email: "admin@opencs.local", label: "Administrator" },
];

export function Login() {
  const { signIn } = useAuth();
  const [email, setEmail] = useState("student@opencs.local");
  const [password, setPassword] = useState("opencs-demo");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [needsVerification, setNeedsVerification] = useState(false);
  const [resendNotice, setResendNotice] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  function fail(cause: unknown) {
    setNeedsVerification(false);
    setResendNotice(null);
    if (cause instanceof ApiError) {
      setNeedsVerification(cause.code === "EMAIL_NOT_VERIFIED");
      setError(cause.message);
    } else {
      setError("Could not sign in. Check your connection and try again.");
    }
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setResendNotice(null);
    setSubmitting(true);
    try {
      await signIn(email.trim().toLowerCase(), password);
    } catch (cause) {
      fail(cause);
    } finally {
      setSubmitting(false);
    }
  }

  async function handleResend() {
    setResendNotice(null);
    try {
      await api.resendVerification(email.trim().toLowerCase());
      setResendNotice("If that account needs verification, a new link is on its way.");
    } catch (cause) {
      fail(cause);
    }
  }

  return (
    <AuthShell>
      <form className="card stack" onSubmit={handleSubmit}>
        <div>
          <h1 style={{ fontSize: 20 }}>Sign in</h1>
          <p className="small muted" style={{ marginBottom: 0 }}>
            Use your course account. Your notebooks and progress stay with you.
          </p>
        </div>

        {error && <div className="notice notice-error">{error}</div>}
        {needsVerification && (
          <div className="notice notice-warn">
            <div className="stack-sm">
              <span>Confirm your email address before signing in.</span>
              <button type="button" className="btn btn-ghost btn-sm" onClick={handleResend}>
                Resend verification email
              </button>
            </div>
          </div>
        )}
        {resendNotice && <div className="notice notice-success">{resendNotice}</div>}

        <label className="field">
          <span className="label">Email</span>
          <input
            className="input"
            type="email"
            autoComplete="username"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
          />
        </label>

        <div className="field">
          <label className="label" htmlFor="login-password">
            Password
          </label>
          <span className="pw-wrap">
            <input
              id="login-password"
              className="input"
              type={showPassword ? "text" : "password"}
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
            <button
              type="button"
              className="pw-toggle"
              onClick={() => setShowPassword((visible) => !visible)}
              aria-label={showPassword ? "Hide password" : "Show password"}
              aria-pressed={showPassword}
              tabIndex={-1}
            >
              {showPassword ? "Hide" : "Show"}
            </button>
          </span>
        </div>

        <button className="btn btn-primary btn-block" type="submit" disabled={submitting}>
          {submitting ? <span className="spinner" /> : null}
          {submitting ? "Signing in…" : "Sign in"}
        </button>

        <div className="small muted" style={{ textAlign: "center" }}>
          New here? <Link to="/signup">Create an account</Link>
        </div>

        <div className="stack-sm">
          <span className="small dim">Demo accounts (development)</span>
          <div className="row" style={{ gap: 6 }}>
            {demoAccounts.map((account) => (
              <button
                key={account.email}
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => {
                  setEmail(account.email);
                  setPassword("opencs-demo");
                }}
              >
                {account.label}
              </button>
            ))}
          </div>
          <span className="small dim">Password for all demo accounts: opencs-demo</span>
        </div>
      </form>
    </AuthShell>
  );
}
