import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../../api/client";
import { useAuth } from "../../app/AuthContext";
import { AuthShell } from "../../components/AuthShell";
import { errorMessage } from "../../components/kit";

type State = "verifying" | "verified" | "failed" | "missing";

export function VerifyEmail() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const { refresh, mode } = useAuth();
  const navigate = useNavigate();

  const [state, setState] = useState<State>(token ? "verifying" : "missing");
  const [error, setError] = useState<string | null>(null);
  const [resendEmail, setResendEmail] = useState("");
  const [resending, setResending] = useState(false);
  const [resendNotice, setResendNotice] = useState<string | null>(null);
  const attempted = useRef(false);

  useEffect(() => {
    if (!token || attempted.current) return;
    // StrictMode mounts twice in development; the token is single-use, so the
    // request must not be replayed.
    attempted.current = true;
    let active = true;
    api
      .verifyEmail(token)
      .then(async () => {
        await refresh();
        if (active) setState("verified");
      })
      .catch((cause) => {
        if (!active) return;
        setError(errorMessage(cause));
        setState("failed");
      });
    return () => {
      active = false;
    };
  }, [token, refresh]);

  async function handleResend(event: React.FormEvent) {
    event.preventDefault();
    if (!resendEmail.trim() || resending) return;
    setResending(true);
    setResendNotice(null);
    try {
      await api.resendVerification(resendEmail.trim().toLowerCase());
      setResendNotice("If that account needs verification, a new link is on its way.");
    } catch (cause) {
      setResendNotice(errorMessage(cause));
    } finally {
      setResending(false);
    }
  }

  const landing = mode === "teach" ? "/classes" : "/home";

  return (
    <AuthShell>
      <div className="card stack">
        <h1 style={{ fontSize: 20 }}>Verify your email</h1>

        {state === "verifying" && (
          <div className="row" style={{ gap: 10, alignItems: "center" }}>
            <span className="spinner" />
            <span className="small muted">Checking your link…</span>
          </div>
        )}

        {state === "verified" && (
          <>
            <div className="notice notice-success">Your email address is confirmed.</div>
            <button
              type="button"
              className="btn btn-primary btn-block"
              onClick={() => navigate(landing, { replace: true })}
            >
              Continue
            </button>
          </>
        )}

        {state === "missing" && (
          <div className="notice notice-error">
            This page needs a verification link. Open the one we emailed you, or request a new
            one below.
          </div>
        )}

        {state === "failed" && (
          <>
            <div className="notice notice-error">{error}</div>
            <form className="stack" onSubmit={handleResend}>
              <div className="field">
                <label className="label" htmlFor="verify-email">
                  Email address
                </label>
                <input
                  id="verify-email"
                  className="input"
                  type="email"
                  autoComplete="email"
                  placeholder="you@university.edu"
                  value={resendEmail}
                  onChange={(event) => setResendEmail(event.target.value)}
                  required
                />
              </div>
              <button className="btn btn-block" type="submit" disabled={resending}>
                {resending ? <span className="spinner" /> : null}
                {resending ? "Sending…" : "Send a new link"}
              </button>
            </form>
          </>
        )}

        {resendNotice && <div className="notice notice-info">{resendNotice}</div>}

        <div className="small muted" style={{ textAlign: "center" }}>
          <Link to="/login">Back to sign in</Link>
        </div>
      </div>
    </AuthShell>
  );
}
