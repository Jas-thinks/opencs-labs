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

const signedUpUser = {
  id: "11111111-1111-1111-1111-111111111111",
  email: "ada@opencs.local",
  display_name: "Ada Lovelace",
  role: "student",
  hub_username: "ada-1a2b3c4d",
  preferences: {},
};

type Call = { url: string; body: unknown };

/** Stub API. `onRegister` decides the /auth/register response. */
function stubApi(onRegister: () => Response) {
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
    if (url.includes("/api/v1/auth/mode")) return json({ mode: "dev", registration: true });
    if (url.includes("/api/v1/auth/register")) return onRegister();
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

async function fillForm(values: {
  name?: string;
  email?: string;
  password?: string;
  confirm?: string;
  code?: string;
}) {
  if (values.name !== undefined) fireEvent.change(screen.getByLabelText("Full name"), { target: { value: values.name } });
  if (values.email !== undefined) {
    fireEvent.change(screen.getByLabelText("Email address"), { target: { value: values.email } });
  }
  if (values.password !== undefined) {
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: values.password } });
  }
  if (values.confirm !== undefined) {
    fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: values.confirm } });
  }
  if (values.code !== undefined) {
    fireEvent.change(screen.getByLabelText(/Class code/), { target: { value: values.code } });
  }
}

function submit() {
  fireEvent.click(screen.getByRole("button", { name: /create account/i }));
}

describe("signup page", () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => vi.unstubAllGlobals());

  it("renders all required fields and links to sign in", async () => {
    const { fn } = stubApi(() => json(signedUpUser, 201));
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Create your account" })).toBeInTheDocument(),
    );
    expect(screen.getByLabelText("Full name")).toBeInTheDocument();
    expect(screen.getByLabelText("Email address")).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
    expect(screen.getByLabelText("Confirm password")).toBeInTheDocument();
    expect(screen.getByLabelText(/Class code/)).toBeInTheDocument();
    expect(screen.getByRole("checkbox")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login");
  });

  it("blocks submission when required fields are empty", async () => {
    const { fn, calls } = stubApi(() => json(signedUpUser, 201));
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Full name"));
    submit();

    expect(await screen.findByText("Enter your full name.")).toBeInTheDocument();
    expect(screen.getByText("Enter your email address.")).toBeInTheDocument();
    expect(screen.getByText("Use at least 8 characters.")).toBeInTheDocument();
    expect(screen.getByText("Please accept the terms to continue.")).toBeInTheDocument();
    expect(calls.some((call) => call.url.includes("/auth/register"))).toBe(false);
  });

  it("reports mismatched passwords without calling the API", async () => {
    const { fn, calls } = stubApi(() => json(signedUpUser, 201));
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Full name"));
    await fillForm({
      name: "Ada Lovelace",
      email: "ada@opencs.local",
      password: "opencs-demo1",
      confirm: "opencs-demo2",
    });
    fireEvent.click(screen.getByRole("checkbox"));
    submit();

    expect(await screen.findByText("Passwords do not match.")).toBeInTheDocument();
    expect(calls.some((call) => call.url.includes("/auth/register"))).toBe(false);
  });

  it("creates the account and redirects to the student home", async () => {
    const { fn, calls } = stubApi(() => json({ user: signedUpUser, expires_in: 3600 }, 201));
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Full name"));
    await fillForm({
      name: "Ada Lovelace",
      email: "Ada@OpenCS.local",
      password: "opencs-demo1",
      confirm: "opencs-demo1",
    });
    fireEvent.click(screen.getByRole("checkbox"));
    submit();

    await waitFor(() =>
      expect(screen.getByRole("heading", { name: /Welcome back, Ada/ })).toBeInTheDocument(),
    );

    const request = calls.find((call) => call.url.includes("/auth/register"));
    expect(request?.body).toEqual({
      full_name: "Ada Lovelace",
      email: "ada@opencs.local",
      password: "opencs-demo1",
      accept_terms: true,
    });
  });

  it("shows a duplicate-email error on the email field", async () => {
    const { fn } = stubApi(() =>
      json({ error: { code: "EMAIL_TAKEN", message: "An account with this email already exists" } }, 409),
    );
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Full name"));
    await fillForm({
      name: "Ada Lovelace",
      email: "ada@opencs.local",
      password: "opencs-demo1",
      confirm: "opencs-demo1",
    });
    fireEvent.click(screen.getByRole("checkbox"));
    submit();

    expect(
      await screen.findByText("An account with this email already exists"),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Create your account" })).toBeInTheDocument();
    expect(screen.getByLabelText("Email address")).toHaveAttribute("aria-invalid", "true");
  });

  it("surfaces server-side validation failures as a notice", async () => {
    const { fn } = stubApi(() =>
      json({ error: { code: "VALIDATION_ERROR", message: "The request payload or query is invalid" } }, 422),
    );
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Full name"));
    await fillForm({
      name: "Ada Lovelace",
      email: "ada@opencs.local",
      password: "opencs-demo1",
      confirm: "opencs-demo1",
    });
    fireEvent.click(screen.getByRole("checkbox"));
    submit();

    expect(
      await screen.findByText("The request payload or query is invalid"),
    ).toBeInTheDocument();
  });

  it("shows a generic error when the backend is unreachable", async () => {
    const { fn } = stubApi(() => {
      throw new TypeError("Failed to fetch");
    });
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Full name"));
    await fillForm({
      name: "Ada Lovelace",
      email: "ada@opencs.local",
      password: "opencs-demo1",
      confirm: "opencs-demo1",
    });
    fireEvent.click(screen.getByRole("checkbox"));
    submit();

    expect(
      await screen.findByText(
        "Could not create your account. Check your connection and try again.",
      ),
    ).toBeInTheDocument();
  });

  it("joins a class with the supplied code after registration", async () => {
    const { fn, calls } = stubApi(() => json({ user: signedUpUser, expires_in: 3600 }, 201));
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Full name"));
    await fillForm({
      name: "Ada Lovelace",
      email: "ada@opencs.local",
      password: "opencs-demo1",
      confirm: "opencs-demo1",
      code: "CS-2410",
    });
    fireEvent.click(screen.getByRole("checkbox"));
    submit();

    await waitFor(() => expect(calls.some((call) => call.url.includes("/courses/join"))).toBe(true));
    const join = calls.find((call) => call.url.includes("/courses/join"));
    expect(join?.body).toEqual({ code: "CS-2410" });
  });

  it("toggles password visibility", async () => {
    const { fn } = stubApi(() => json(signedUpUser, 201));
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Password"));
    const field = screen.getByLabelText("Password");
    expect(field).toHaveAttribute("type", "password");
    fireEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(field).toHaveAttribute("type", "text");
    fireEvent.click(screen.getByRole("button", { name: "Hide password" }));
    expect(field).toHaveAttribute("type", "password");
  });

  it("reads a password below the minimum as too short, not as strong", async () => {
    const { fn } = stubApi(() => json(signedUpUser, 201));
    vi.stubGlobal("fetch", fn);
    renderAt("/signup");

    await waitFor(() => screen.getByLabelText("Password"));
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "a1" } });
    // Complex but far too short: the label must not claim the policy is met.
    expect(screen.getByText("Too short")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "opencs-demo1" } });
    expect(screen.getByText("Good")).toBeInTheDocument();
  });

  it("warns when self-service registration is disabled", async () => {
    const { fn } = stubApi(() => json(signedUpUser, 201));
    const closed = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/auth/mode")) {
        return json({ mode: "dev", registration: false, verification_required: false });
      }
      if (url.includes("/api/v1/me")) {
        return json({ error: { code: "UNAUTHENTICATED", message: "no" } }, 401);
      }
      return fn(input);
    });
    vi.stubGlobal("fetch", closed);
    renderAt("/signup");

    expect(await screen.findByText(/registration is disabled for this deployment/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /create account/i })).toBeDisabled();
  });
});
