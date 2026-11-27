import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../app/AuthContext";
import { AppRoutes } from "../app/routes";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const user = {
  id: "11111111-1111-1111-1111-111111111111",
  email: "ada@opencs.local",
  display_name: "Ada Lovelace",
  role: "student",
  hub_username: "ada-1a2b3c4d",
  preferences: {},
};

type Call = { url: string; body: unknown };

function stubApi(routes: {
  register?: () => Response;
  verify?: () => Response;
  resend?: () => Response;
}) {
  const calls: Call[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString();
    let body: unknown = null;
    if (typeof init?.body === "string") {
      try {
        body = JSON.parse(init.body);
      } catch {
        body = init.body;
      }
    }
    calls.push({ url, body });

    if (url.includes("/api/v1/me/home")) {
      return json({ courses: [], due_soon: [], posts: [], feedback: [] });
    }
    if (url.includes("/api/v1/learning/paths")) {
      return json({ paths: [], total_lessons: 0, completed_lessons: 0 });
    }
    if (url.includes("/api/v1/practice/progress")) {
      return json({ topics: [], total_exercises: 0, completed_exercises: 0 });
    }
    if (url.includes("/api/v1/courses")) return json({ courses: [] });
    if (url.includes("/api/v1/me/notifications/count")) return json({ unread: 0 });
    if (url.includes("/api/v1/auth/mode")) {
      return json({ mode: "dev", registration: true, verification_required: true });
    }
    if (url.includes("/api/v1/auth/register") && routes.register) return routes.register();
    if (url.includes("/api/v1/auth/verify-email") && routes.verify) return routes.verify();
    if (url.includes("/api/v1/auth/resend-verification") && routes.resend) return routes.resend();
    if (url.includes("/api/v1/auth/login")) {
      return json({ error: { code: "EMAIL_NOT_VERIFIED", message: "Verify your email address before signing in" } }, 403);
    }
    if (url.includes("/api/v1/me")) {
      return json({ error: { code: "UNAUTHENTICATED", message: "no" } }, 401);
    }
    return json({ error: { code: "NOT_STUBBED", message: url } }, 404);
  });
  return { fn, calls };
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>,
  );
}

async function fillSignup(email = "ada@opencs.local") {
  fireEvent.change(screen.getByLabelText("Full name"), { target: { value: "Ada Lovelace" } });
  fireEvent.change(screen.getByLabelText("Email address"), { target: { value: email } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "opencs-demo1" } });
  fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: "opencs-demo1" } });
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: /create account/i }));
}

describe("email verification", () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => vi.unstubAllGlobals());

  it("shows a check-your-email panel instead of navigating when verification is required", async () => {
    const { fn } = stubApi({
      register: () => json({ user, expires_in: 3600, verification_required: true }, 201),
    });
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Full name"));
    await fillSignup();

    expect(await screen.findByRole("heading", { name: "Check your email" })).toBeInTheDocument();
    expect(screen.getByText("ada@opencs.local")).toBeInTheDocument();
    // Still on the signup screen: no session was granted.
    expect(screen.queryByRole("heading", { name: /Welcome back/ })).not.toBeInTheDocument();
  });

  it("resends the verification email from the pending panel", async () => {
    const { fn, calls } = stubApi({
      register: () => json({ user, expires_in: 3600, verification_required: true }, 201),
      resend: () => json({ ok: true }),
    });
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Full name"));
    await fillSignup();
    await screen.findByRole("heading", { name: "Check your email" });

    fireEvent.click(screen.getByRole("button", { name: /resend verification email/i }));

    await waitFor(() =>
      expect(screen.getByText(/Verification email sent again/)).toBeInTheDocument(),
    );
    const resend = calls.find((call) => call.url.includes("/auth/resend-verification"));
    expect(resend?.body).toEqual({ email: "ada@opencs.local" });
  });

  it("confirms the address and continues from the emailed link", async () => {
    let signedIn = false;
    const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      void init;
      if (url.includes("/api/v1/auth/verify-email")) {
        signedIn = true;
        return json({ user, expires_in: 3600 }, 200);
      }
      if (url.includes("/api/v1/me/home")) {
        return json({ courses: [], due_soon: [], posts: [], feedback: [] });
      }
      if (url.includes("/api/v1/learning/paths")) {
        return json({ paths: [], total_lessons: 0, completed_lessons: 0 });
      }
      if (url.includes("/api/v1/practice/progress")) {
        return json({ topics: [], total_exercises: 0, completed_exercises: 0 });
      }
      if (url.includes("/api/v1/courses")) return json({ courses: [] });
      if (url.includes("/api/v1/me/notifications/count")) return json({ unread: 0 });
      if (url.includes("/api/v1/me") && signedIn) return json(user);
      if (url.includes("/api/v1/me")) {
        return json({ error: { code: "UNAUTHENTICATED", message: "no" } }, 401);
      }
      return json({ error: { code: "NOT_STUBBED", message: url } }, 404);
    });
    vi.stubGlobal("fetch", fn);

    renderAt("/verify-email?token=abc123");

    expect(await screen.findByText("Your email address is confirmed.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: /Welcome back, Ada/ })).toBeInTheDocument(),
    );
  });

  it("offers a new link when the token is rejected", async () => {
    const { fn, calls } = stubApi({
      verify: () =>
        json(
          { error: { code: "INVALID_VERIFICATION_TOKEN", message: "This verification link is invalid or has expired" } },
          400,
        ),
      resend: () => json({ ok: true }),
    });
    vi.stubGlobal("fetch", fn);
    renderAt("/verify-email?token=stale");

    expect(
      await screen.findByText("This verification link is invalid or has expired"),
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "ada@opencs.local" },
    });
    fireEvent.click(screen.getByRole("button", { name: /send a new link/i }));

    await waitFor(() =>
      expect(calls.some((call) => call.url.includes("/auth/resend-verification"))).toBe(true),
    );
  });

  it("does not call the API when the link carries no token", async () => {
    const { fn, calls } = stubApi({});
    vi.stubGlobal("fetch", fn);
    renderAt("/verify-email");

    expect(
      await screen.findByText(/This page needs a verification link/),
    ).toBeInTheDocument();
    expect(calls.some((call) => call.url.includes("/auth/verify-email"))).toBe(false);
  });

  it("tells an unverified user to verify when they try to sign in", async () => {
    const { fn, calls } = stubApi({ resend: () => json({ ok: true }) });
    vi.stubGlobal("fetch", fn);
    renderAt("/login");

    await waitFor(() => screen.getByRole("heading", { name: "Sign in" }));
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(
      await screen.findByText("Verify your email address before signing in"),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /resend verification email/i }));
    await waitFor(() =>
      expect(calls.some((call) => call.url.includes("/auth/resend-verification"))).toBe(true),
    );
  });
});
