import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError } from "../../api/client";
import { useAuth } from "../../app/AuthContext";
import { AuthShell } from "../../components/AuthShell";
import { errorMessage } from "../../components/kit";

type Field = "fullName" | "email" | "password" | "confirmPassword" | "terms";

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const PASSWORD_MIN = 8;
const PASSWORD_MAX_BYTES = 72;

/** Server policy, mirrored so the user sees the same rule before submitting. */
function passwordProblem(value: string, encoder: TextEncoder): string | null {
  if (value.length < PASSWORD_MIN) return "Use at least 8 characters.";
  if (!/[A-Za-z]/.test(value) || !/\d/.test(value)) {
    return "Include at least one letter and one number.";
  }
  if (encoder.encode(value).length > PASSWORD_MAX_BYTES) return "Use at most 72 bytes.";
  return null;
}

/** 0–4 score driving the strength meter. */
function passwordScore(value: string): number {
  if (!value) return 0;
  // Below the server minimum the only honest reading is "too short".
  if (value.length < PASSWORD_MIN) return 0;
  let score = 1;
  if (/[a-z]/.test(value) && /[A-Z]/.test(value)) score += 1;
  if (/\d/.test(value)) score += 1;
  if (/[^A-Za-z0-9]/.test(value)) score += 1;
  return score;
}

const STRENGTH_LABEL = ["Too short", "Weak", "Fair", "Good", "Strong"];
const STRENGTH_CLASS = ["is-weak", "is-weak", "is-fair", "is-good", "is-strong"];

export function Signup() {
  const { signUp } = useAuth();
  const navigate = useNavigate();

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [classCode, setClassCode] = useState("");
  const [acceptTerms, setAcceptTerms] = useState(false);
  const [showPassword, setShowPassword] = useState(false);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<Field, string>>>({});
  const [registrationOpen, setRegistrationOpen] = useState<boolean | null>(null);
  const [pendingEmail, setPendingEmail] = useState<string | null>(null);
  const [resendNotice, setResendNotice] = useState<string | null>(null);
  const [resending, setResending] = useState(false);

  const encoder = useMemo(() => new TextEncoder(), []);
  const strength = useMemo(() => passwordScore(password), [password]);

  useEffect(() => {
    let active = true;
    api
      .authMode()
      .then((mode) => {
        if (active) setRegistrationOpen(mode.registration);
      })
      .catch(() => {
        // The mode probe is advisory; let the submit path report the real error.
        if (active) setRegistrationOpen(true);
      });
    return () => {
      active = false;
    };
  }, []);

  function validate(): Partial<Record<Field, string>> {
    const problems: Partial<Record<Field, string>> = {};
    if (fullName.trim().length < 2) {
      problems.fullName = "Enter your full name.";
    }
    const cleanEmail = email.trim();
    if (!cleanEmail) {
      problems.email = "Enter your email address.";
    } else if (cleanEmail.length > 254 || !EMAIL_RE.test(cleanEmail)) {
      problems.email = "Enter a valid email address.";
    }
    const passwordIssue = passwordProblem(password, encoder);
    if (passwordIssue) {
      problems.password = passwordIssue;
    }
    if (!confirmPassword) {
      problems.confirmPassword = "Repeat your password.";
    } else if (confirmPassword !== password) {
      problems.confirmPassword = "Passwords do not match.";
    }
    if (!acceptTerms) {
      problems.terms = "Please accept the terms to continue.";
    }
    return problems;
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (submitting) return;

    setError(null);
    setResendNotice(null);
    const problems = validate();
    setFieldErrors(problems);
    if (Object.keys(problems).length > 0) return;

    const cleanEmail = email.trim().toLowerCase();
    setSubmitting(true);
    try {
      const needsVerification = await signUp({
        full_name: fullName.trim(),
        email: cleanEmail,
        password,
        accept_terms: acceptTerms,
      });

      if (needsVerification) {
        // No session yet: show the check-your-email panel instead of navigating.
        setPendingEmail(cleanEmail);
        return;
      }

      if (classCode.trim()) {
        try {
          await api.joinCourse(classCode.trim());
        } catch (cause) {
          navigate("/classes", {
            replace: true,
            state: { joinWarning: `We could not join that class: ${errorMessage(cause)}` },
          });
          return;
        }
      }
      navigate("/home", { replace: true });
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "EMAIL_TAKEN") {
        // Merge so any other inline problem the user saw is preserved.
        setFieldErrors((previous) => ({ ...previous, email: cause.message }));
      } else if (cause instanceof ApiError) {
        setError(cause.message);
      } else {
        setError("Could not create your account. Check your connection and try again.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleResend() {
    if (!pendingEmail || resending) return;
    setResendNotice(null);
    setError(null);
    setResending(true);
    try {
      await api.resendVerification(pendingEmail);
      setResendNotice("Verification email sent again. Check your inbox.");
    } catch (cause) {
      setError(errorMessage(cause));
    } finally {
      setResending(false);
    }
  }

  const disabled = submitting || registrationOpen === false;

  if (pendingEmail) {
    return (
      <AuthShell maxWidth={460}>
        <div className="card stack">
          <div>
            <h1 style={{ fontSize: 20 }}>Check your email</h1>
            <p className="small muted" style={{ marginBottom: 0 }}>
              We sent a verification link to <strong>{pendingEmail}</strong>. Open it to
              finish creating your account.
            </p>
          </div>

          {resendNotice && <div className="notice notice-success">{resendNotice}</div>}
          {error && <div className="notice notice-error">{error}</div>}

          <button
            type="button"
            className="btn btn-primary btn-block"
            onClick={handleResend}
            disabled={resending}
          >
            {resending ? <span className="spinner" /> : null}
            {resending ? "Sending…" : "Resend verification email"}
          </button>

          <div className="small muted" style={{ textAlign: "center" }}>
            Already confirmed? <Link to="/login">Sign in</Link>
          </div>
        </div>
      </AuthShell>
    );
  }

  return (
    <AuthShell maxWidth={460}>
      <form className="card stack" onSubmit={handleSubmit} noValidate>
        <div>
          <h1 style={{ fontSize: 20 }}>Create your account</h1>
          <p className="small muted" style={{ marginBottom: 0 }}>
            One account keeps your notebooks, practice and grades together.
          </p>
        </div>

        {registrationOpen === false && (
          <div className="notice notice-warn">
            Self-service registration is disabled for this deployment. Ask your instructor
            for an account.
          </div>
        )}
        {error && <div className="notice notice-error">{error}</div>}

        <div className="field">
          <label className="label" htmlFor="signup-name">
            Full name
          </label>
          <input
            id="signup-name"
            className="input"
            type="text"
            autoComplete="name"
            placeholder="Ada Lovelace"
            value={fullName}
            onChange={(event) => setFullName(event.target.value)}
            aria-invalid={Boolean(fieldErrors.fullName)}
            aria-describedby={fieldErrors.fullName ? "signup-name-error" : undefined}
            disabled={disabled}
            required
          />
          {fieldErrors.fullName && (
            <span className="field-error" id="signup-name-error">
              {fieldErrors.fullName}
            </span>
          )}
        </div>

        <div className="field">
          <label className="label" htmlFor="signup-email">
            Email address
          </label>
          <input
            id="signup-email"
            className="input"
            type="email"
            autoComplete="email"
            placeholder="you@university.edu"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            aria-invalid={Boolean(fieldErrors.email)}
            aria-describedby={fieldErrors.email ? "signup-email-error" : undefined}
            disabled={disabled}
            required
          />
          {fieldErrors.email && (
            <span className="field-error" id="signup-email-error">
              {fieldErrors.email}
            </span>
          )}
        </div>

        <div className="field">
          <label className="label" htmlFor="signup-password">
            Password
          </label>
          <span className="pw-wrap">
            <input
              id="signup-password"
              className="input"
              type={showPassword ? "text" : "password"}
              autoComplete="new-password"
              placeholder="At least 8 characters"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              aria-invalid={Boolean(fieldErrors.password)}
              aria-describedby="password-strength"
              disabled={disabled}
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
          {password && (
            <span id="password-strength" className="strength">
              <span className="strength-track" aria-hidden="true">
                {[1, 2, 3, 4].map((step) => (
                  <span
                    key={step}
                    className={`strength-seg${step <= strength ? ` ${STRENGTH_CLASS[strength]}` : ""}`}
                  />
                ))}
              </span>
              <span className="small dim">{STRENGTH_LABEL[strength]}</span>
            </span>
          )}
          {fieldErrors.password && <span className="field-error">{fieldErrors.password}</span>}
        </div>

        <div className="field">
          <label className="label" htmlFor="signup-confirm">
            Confirm password
          </label>
          <input
            id="signup-confirm"
            className="input"
            type={showPassword ? "text" : "password"}
            autoComplete="new-password"
            placeholder="Repeat your password"
            value={confirmPassword}
            onChange={(event) => setConfirmPassword(event.target.value)}
            aria-invalid={Boolean(fieldErrors.confirmPassword)}
            aria-describedby={fieldErrors.confirmPassword ? "signup-confirm-error" : undefined}
            disabled={disabled}
            required
          />
          {fieldErrors.confirmPassword && (
            <span className="field-error" id="signup-confirm-error">
              {fieldErrors.confirmPassword}
            </span>
          )}
        </div>

        <div className="field">
          <label className="label" htmlFor="signup-class-code">
            Class code <span className="field-hint">(optional)</span>
          </label>
          <input
            id="signup-class-code"
            className="input"
            type="text"
            autoComplete="off"
            placeholder="From your instructor, e.g. CS-2410"
            value={classCode}
            onChange={(event) => setClassCode(event.target.value)}
            disabled={disabled}
          />
        </div>

        <label className="check" htmlFor="signup-terms">
          <input
            id="signup-terms"
            type="checkbox"
            checked={acceptTerms}
            onChange={(event) => setAcceptTerms(event.target.checked)}
            disabled={disabled}
            aria-invalid={Boolean(fieldErrors.terms)}
          />
          <span className="small">
            I agree to the Terms of Service and Privacy Policy.
          </span>
        </label>
        {fieldErrors.terms && <span className="field-error">{fieldErrors.terms}</span>}

        <button className="btn btn-primary btn-block" type="submit" disabled={disabled}>
          {submitting ? <span className="spinner" /> : null}
          {submitting ? "Creating account…" : "Create account"}
        </button>

        <div className="small muted" style={{ textAlign: "center" }}>
          Already have an account? <Link to="/login">Sign in</Link>
        </div>
      </form>
    </AuthShell>
  );
}
