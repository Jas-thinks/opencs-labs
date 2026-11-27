import type { ReactNode } from "react";

/**
 * Centred auth page chrome shared by sign in, sign up and email verification.
 * Keeps the brand lockup and background gradient identical across the three
 * entry points instead of copying the markup into each page.
 */
export function AuthShell({
  children,
  maxWidth = 420,
}: {
  children: ReactNode;
  maxWidth?: number;
}) {
  return (
    <div className="auth-shell">
      <div style={{ width: "100%", maxWidth }} className="stack">
        <div className="row" style={{ gap: 11, justifyContent: "center", marginBottom: 6 }}>
          <span className="brand-mark" style={{ width: 38, height: 38, fontSize: 19 }}>
            O
          </span>
          <div>
            <div style={{ fontSize: 21, fontWeight: 750, letterSpacing: "-0.4px" }}>OpenCS Labs</div>
            <div className="small dim">Learn · Practise · Analyse</div>
          </div>
        </div>
        {children}
      </div>
    </div>
  );
}
