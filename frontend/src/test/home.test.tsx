import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "../app/AuthContext";
import { AppRoutes } from "../app/routes";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const student = {
  id: "s1",
  email: "ada@opencs.local",
  display_name: "Ada Lovelace",
  role: "student",
  hub_username: "ada",
  preferences: {},
  teaching: {
    is_teacher: false,
    staff_course_count: 0,
    student_course_count: 1,
    can_create_courses: false,
  },
};

const lesson = (slug: string, title: string, status: string, minutes = 12) => ({
  slug,
  title,
  summary: "",
  objective: "",
  estimated_minutes: minutes,
  position: 1,
  status,
  dataset_slugs: [],
  exercise_slugs: [],
  has_notebook_activity: false,
});

const PATHS = {
  paths: [
    {
      slug: "data-analysis",
      title: "Data Analysis",
      description: "",
      modules: [
        {
          slug: "pandas",
          title: "Pandas",
          description: "",
          position: 1,
          total_lessons: 4,
          completed_lessons: 1,
          lessons: [
            lesson("intro", "Introduction", "completed"),
            lesson("frames", "DataFrames in depth", "in_progress", 18),
          ],
        },
      ],
      total_lessons: 4,
      completed_lessons: 1,
      progress_percent: 25,
    },
  ],
  total_lessons: 20,
  completed_lessons: 7,
};

const HOME = {
  courses: [{ id: "c1", code: "CS-2410", name: "Data Wrangling", status: "active" }],
  due_soon: [
    {
      assignment_id: "a1",
      title: "Homework 3",
      course_id: "c1",
      course_code: "CS-2410",
      due_at: "2026-12-01T23:59:00Z",
      is_overdue: true,
    },
  ],
  posts: [
    {
      id: "p1",
      course_id: "c1",
      course_code: "CS-2410",
      kind: "announcement",
      title: "Week 2 is live",
      excerpt: "Read it",
      is_read: false,
      published_at: "2026-11-20T10:00:00Z",
    },
  ],
  feedback: [],
};

const COURSES = {
  courses: [
    {
      id: "c1",
      name: "Data Wrangling",
      code: "CS-2410",
      term: "2027 Spring",
      status: "active",
      description: "",
      role_in_course: "student",
    },
    {
      id: "c2",
      name: "Teaching Only",
      code: "TA-1",
      term: "2027",
      status: "active",
      description: "",
      role_in_course: "ta",
    },
  ],
};

/** `overrides` lets a test replace a single endpoint's response. */
function stub(overrides: Record<string, () => Response> = {}) {
  const base: [string, () => Response][] = [
    ["/api/v1/me/notifications/count", () => json({ unread: 0 })],
    ["/api/v1/me/home", () => json(HOME)],
    ["/api/v1/learning/paths", () => json(PATHS)],
    ["/api/v1/practice/progress", () => json({ topics: [], total_exercises: 42, completed_exercises: 9 })],
    ["/api/v1/courses", () => json(COURSES)],
    ["/api/v1/me", () => json(student)],
  ];
  const routes = Object.entries(overrides).length
    ? base.map(([prefix, handler]) => [prefix, overrides[prefix] ?? handler] as [string, () => Response])
    : base;
  return vi.fn(async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input.toString();
    for (const [prefix, handler] of routes) if (url.includes(prefix)) return handler();
    return json({ error: { code: "NOT_STUBBED", message: url } }, 404);
  });
}

function renderHome() {
  return render(
    <MemoryRouter initialEntries={["/home"]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("student dashboard", () => {
  beforeEach(() => vi.restoreAllMocks());
  afterEach(() => vi.unstubAllGlobals());

  it("renders real stat totals from the API, not placeholders", async () => {
    vi.stubGlobal("fetch", stub());
    renderHome();

    await waitFor(() => screen.getByRole("heading", { name: /Welcome back, Ada/ }));
    expect(screen.getByText("7/20")).toBeInTheDocument();
    expect(screen.getByText("9/42")).toBeInTheDocument();
    expect(screen.getByText("Lessons completed")).toBeInTheDocument();
    expect(screen.getByText("Exercises completed")).toBeInTheDocument();
  });

  it("lists only in-progress lessons and links to them", async () => {
    vi.stubGlobal("fetch", stub());
    renderHome();

    await screen.findByRole("heading", { name: "Continue learning" });
    const link = screen.getByRole("link", { name: /DataFrames in depth/ });
    expect(link).toHaveAttribute("href", "/learn/frames");
    expect(screen.queryByText("Introduction")).not.toBeInTheDocument();
  });

  it("shows an empty state when nothing is in progress", async () => {
    const noProgress = {
      ...PATHS,
      paths: [
        {
          ...PATHS.paths[0],
          modules: [
            {
              ...PATHS.paths[0].modules[0],
              lessons: [lesson("intro", "Introduction", "completed")],
            },
          ],
        },
      ],
    };
    vi.stubGlobal("fetch", stub({ "/api/v1/learning/paths": () => json(noProgress) }));
    renderHome();

    await screen.findByRole("heading", { name: "Start learning" });
    expect(screen.getByText("Nothing in progress")).toBeInTheDocument();
  });

  it("renders due work with an overdue tag and a details link", async () => {
    vi.stubGlobal("fetch", stub());
    renderHome();

    await screen.findByText("Homework 3");
    expect(screen.getByText("Overdue")).toBeInTheDocument();
    const details = screen.getByRole("link", { name: /Homework 3/ });
    expect(details).toHaveAttribute("href", "/classes/c1/classwork/a1");
  });

  it("does not fabricate a mentor list or follow buttons", async () => {
    vi.stubGlobal("fetch", stub());
    renderHome();

    await screen.findByRole("heading", { name: /Welcome back, Ada/ });
    expect(screen.queryByText(/Software Developer/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Follow$/i })).not.toBeInTheDocument();
    expect(screen.queryByText("Understanding Concept Of React")).not.toBeInTheDocument();
  });

  it("shows only courses the student is enrolled in on the rail", async () => {
    vi.stubGlobal("fetch", stub());
    renderHome();

    await screen.findByText("Data Wrangling");
    expect(screen.queryByText("Teaching Only")).not.toBeInTheDocument();
  });

  it("surfaces a load failure with a retry action", async () => {
    vi.stubGlobal(
      "fetch",
      stub({
        "/api/v1/me/home": () =>
          json({ error: { code: "INTERNAL_ERROR", message: "Something broke" } }, 500),
      }),
    );
    renderHome();

    expect(await screen.findByText("Something broke")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });
});
