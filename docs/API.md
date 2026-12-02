# OpenCS Labs — API reference

Base path: `OPENCE_API_PREFIX` (default `/api/v1`). All application endpoints
require an authenticated session: either the `opencs_session` HttpOnly cookie
set by `POST /auth/login`, or an `Authorization: Bearer <token>` header from
`POST /auth/token`.

Errors are structured and stable:

```json
{ "error": { "code": "NOT_FOUND", "message": "dataset not found", "details": {} } }
```

Common codes: `UNAUTHENTICATED` (401), `FORBIDDEN` (403), `NOT_FOUND` (404),
`CONFLICT` / `NO_AUTOMATED_CHECKS` / `NO_NOTEBOOK` (409), `VALIDATION_ERROR`
(422), `CAPACITY_EXHAUSTED` / `UPSTREAM_UNAVAILABLE` (503).

Interactive documentation is served at `GET /api/docs`.

---

## Authentication

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/login` | Dev-mode email+password sign-in; sets the session cookie |
| POST | `/auth/register` | Self-service sign-up; creates a student account |
| POST | `/auth/verify-email` | Confirm the emailed registration link |
| POST | `/auth/resend-verification` | Re-send the verification email |
| POST | `/auth/token` | Exchange credentials for a bearer token (CLI, load tests) |
| POST | `/auth/logout` | Clear the session cookie |
| GET  | `/auth/mode` | `{ mode, registration, verification_required }` |

`LoginResponse`: `{ user: UserOut, expires_in: number, verification_required: boolean }`

### `POST /auth/register`

Body: `{ full_name, email, password, accept_terms }` — exactly these four
fields. `role`, `hub_username`, `is_active`, `password_hash` and the
verification timestamps are decided server-side and cannot be set from the
request.

| Status | Meaning |
|---|---|
| 201 | Account created. Sets the session cookie, unless verification is required |
| 403 `FORBIDDEN` | Self-service registration is disabled for this deployment |
| 409 `EMAIL_TAKEN` | An account with this email already exists |
| 422 `VALIDATION_ERROR` | Bad email, weak password, blank name, or terms not accepted |
| 429 `RATE_LIMITED` | More than `OPENCE_RATE_LIMIT_REGISTER_PER_MINUTE` per minute |
| 503 `UPSTREAM_UNAVAILABLE` | Verification email could not be sent; the account was rolled back |

Password policy: at least 8 characters, at least one letter and one digit, at
most 72 bytes (bcrypt's limit).

When email verification is enabled the account is created **without** a
session and the response carries `verification_required: true`. The account
cannot sign in until the emailed link is used.

### `POST /auth/verify-email`

Body: `{ token }`. Success returns `LoginResponse` and sets the session cookie,
so confirming the address signs the user in. Unknown, expired and already-used
tokens all return `400 INVALID_VERIFICATION_TOKEN` with the same message.

### `POST /auth/resend-verification`

Body: `{ email }`. Always returns `{ "ok": true }` — it never reveals whether
the address exists. Rate limited by
`OPENCE_RATE_LIMIT_RESEND_VERIFICATION_PER_MINUTE`. No-op for unknown or
already-verified addresses.

### Production registration

Registration is refused in production unless
`OPENCE_SELF_REGISTRATION_IN_PRODUCTION=true`, which additionally requires
`OPENCE_REGISTRATION_ENABLED=true`, `OPENCE_EMAIL_VERIFICATION_REQUIRED=true`
and a configured `OPENCE_SMTP_HOST`. See
`docs/deployment/NETWORK_AND_SECURITY.md`.

## Profile

| Method | Path | Purpose |
|---|---|---|
| GET | `/me` | Current user and role |
| GET | `/me/preferences` | Allowed preferences |
| PATCH | `/me/preferences` | Update `theme`, `editor_font_size`, `default_notebook_profile` |
| GET | `/me/courses` | Course memberships |

`UserOut`: `{ id, email, display_name, role, hub_username, preferences }`

## Learning

| Method | Path | Purpose |
|---|---|---|
| GET  | `/learning/paths` | Published paths with modules, lessons and progress |
| GET  | `/learning/modules` | Flat module list with `path_slug` |
| GET  | `/learning/lessons/{slug}` | Full lesson content and progress |
| POST | `/learning/lessons/{slug}/progress` | `{ status, last_section? }` |
| POST | `/learning/lessons/{slug}/launch` | Create the lesson notebook and return its URL |
| POST | `/learning/events` | Batched page interactions `{ events: [{ lesson_slug, stage, block_id, kind, at? }] }` (≤ 200 per call, 60 calls/min) |

`LessonDetail.content` is the authored `stages` array (seven stages:
explore, understand, inspect, execute, visualize, debug, practice), plus
`takeaways` and `glossary`. Blocks may be `markdown`, `code`, `output`,
`table`, `chart`, `callout`, `steps`, `mistakes`, `checklist`, and (schema v2,
ADR-012) `exercise`, `debug`, `quiz`, `book_ref`. `code` blocks are editable
and run in the browser (Pyodide) unless `runnable: false`; optional `setup`,
`datasets`, `expected`, `timeout_seconds`. Learn-stage exercise/debug checks
run client-side; they are learning aids, not grades.

Event `kind`: `view`, `run`, `check_pass`, `check_fail`, `hint`, `quiz_pass`,
`quiz_fail`. Timestamps older than 24 h or in the future are replaced by the
server time; unknown lessons are dropped (`{ accepted: n }`).

## Practice

| Method | Path | Purpose |
|---|---|---|
| GET  | `/practice/exercises` | Filter by `topic`, `difficulty` (Easy/Medium/Hard), `q` |
| GET  | `/practice/topics` | Topic counts |
| GET  | `/practice/progress` | Per-topic attempts and completions |
| GET  | `/practice/exercises/{slug}` | Exercise detail, hints, datasets |
| POST | `/practice/exercises/{slug}/attempts` | Start an attempt; creates the starter notebook |
| GET  | `/practice/attempts/{id}` | Own attempt status |
| POST | `/practice/attempts/{id}/evaluate` | Run automated checks in the sandbox |
| GET  | `/practice/attempts/{id}/feedback` | Retrieve stored feedback |
| POST | `/practice/exercises/{slug}/submissions` | Sandbox submit `{ source }`: graded server-side with **all** tests |
| GET  | `/practice/exercises/{slug}/submissions` | My sandbox and notebook submissions (newest first) |

`AttemptCreateResponse`: `{ attempt, notebook, url, hints }`.
Evaluation returns `FeedbackResponse`: `{ attempt_id, status, passed, score,
tests, message, evaluated_at }`. Solution code is never serialised.

Exercise detail also returns `starter_code` (the starter notebook flattened to
one script), `sample_tests` (tests flagged `sample: true`, or the first test
when there are at least two — these run in the browser), `hidden_test_count`
and `timeout_seconds`. Hidden tests never leave the server. A sandbox
submission records a `PracticeAttempt` with `mode = "sandbox"` and the
submitted `source`; the result (`SandboxResult`) marks each test `sample`.

## Dataset catalogue

| Method | Path | Purpose |
|---|---|---|
| GET | `/datasets` | Search/list (`q`, `category`, `tag`, `limit`, `offset`) |
| GET | `/datasets/categories` | Category counts |
| GET | `/datasets/{slug}` | Detail: schema, preview, versions, licence |
| GET | `/datasets/{slug}/preview` | Bounded live preview (`limit` ≤ 100) |
| GET | `/datasets/{slug}/snippet` | Validated loading code (**never executes**) |
| GET | `/datasets/{slug}/versions` | Version history with checksums |

`SnippetResponse`:

```json
{
  "dataset_id": "iris",
  "version": 1,
  "language": "python",
  "cell_type": "code",
  "auto_execute": false,
  "code": "import pandas as pd\n\n# Iris (v1) — read-only OpenCS dataset\ndf = pd.read_csv('/opt/opencs/datasets/iris/v1/iris.csv')\ndf.head()",
  "path": "/opt/opencs/datasets/iris/v1/iris.csv",
  "read_only": true
}
```

`auto_execute` is always `false`. The path is composed server-side from the
manifest; the browser cannot contribute a path segment.

## Notebooks

| Method | Path | Purpose |
|---|---|---|
| GET    | `/notebooks/server` | Current user's server state |
| POST   | `/notebooks/server/start` | Request a spawn (rate limited) |
| POST   | `/notebooks/server/stop` | Request a shutdown |
| GET    | `/notebooks` | Own notebook metadata (adopts files from JupyterLab) |
| POST   | `/notebooks` | Create a notebook (`{ title }`) |
| PATCH  | `/notebooks/{id}` | Rename |
| DELETE | `/notebooks/{id}` | Delete (204) |
| GET    | `/notebooks/{id}/open` | Authorized open URL |
| GET    | `/notebooks/{id}/download` | Download the `.ipynb` |
| PUT    | `/notebooks/{id}/autosave` | Snapshot the document (`{ base_version, document }`) |
| POST   | `/notebooks/{id}/heartbeat` | Presence/heartbeat (`{ client }`) |
| GET    | `/notebooks/{id}/versions` | Immutable revisions (`kind`, `limit`) |
| GET    | `/notebooks/{id}/versions/{n}/download` | Download an exact revision |

`ServerStateOut`: `{ running, ready, status, pending, url }`.

Ownership is enforced on every operation; another user's notebook is reported
as `404`, indistinguishable from missing. Course staff may read revisions of a
notebook that was submitted to their course.

### Autosave and versions

`PUT /notebooks/{id}/autosave` returns:

```json
{ "version": 13, "saved": true, "sha256": "…", "saved_at": "…", "version_number": 7 }
```

Identical content is a successful no-op (`saved: false`) even with a stale
`base_version`. Changed content with a stale `base_version` returns
`409 VERSION_CONFLICT` with `details.current_version` and
`details.latest_sha256`; reload the latest version and re-apply. Autosave is
rate limited to 12 requests/minute per notebook.

## Courses and roster

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/courses` | authenticated | Courses you are enrolled in or staff |
| POST | `/courses` | global instructor/admin | Create a class; the creator becomes its instructor |
| GET | `/courses/{course_id}` | member | Course detail (`join_code` shown to instructors only) |
| PATCH | `/courses/{course_id}` | instructor | Edit name/term/description; `status: archived` makes it read-only |
| GET | `/courses/{course_id}/roster` | staff | Roster with progress/grade summary (students) |
| GET | `/courses/{course_id}/members` | staff | Everyone in the class with their course role |
| POST | `/courses/{course_id}/members` | instructor | Add by email `{emails[], role_in_course}` → `{added, updated, unknown}` |
| POST | `/courses/{course_id}/enrollments` | instructor/admin | Bulk enroll/update |
| PATCH | `/courses/{course_id}/enrollments/{user_id}` | instructor/admin | Change `role_in_course` |
| DELETE | `/courses/{course_id}/enrollments/{user_id}` | instructor/admin | Remove a member |
| POST / DELETE | `/courses/{course_id}/join-code` | instructor | Rotate / disable the self-enrolment code |
| POST | `/courses/join` | authenticated | `{code}` → enrol as student (404 for unknown, disabled or archived) |
| GET | `/courses/{course_id}/gradebook` | staff | Students × assignments: state, score, weighted % (returned work) |

A class always keeps at least one instructor: removing or demoting the last one
returns `409 LAST_INSTRUCTOR`.

Course roles are `student`, `ta` and `instructor`. Non-members receive `404`;
members without the required role receive `403`. A global `admin` bypasses
course scoping.

`RosterRow`: `{ user_id, display_name, email, role_in_course, assigned,
submitted, completed, average_score, late_count, ungraded_count,
last_active_at }`.

## Assignments and rubrics

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/courses/{course_id}/assignments` | instructor/admin | Create assignment (adds a default "Overall" rubric) |
| GET | `/courses/{course_id}/assignments` | member | List. Students: visible only, with `my_submission`. Staff: all non-archived (`include_archived=true` for all), with `submission_count` |
| GET | `/assignments/{assignment_id}` | member | Detail |
| PATCH | `/assignments/{assignment_id}` | instructor/admin | Update (unpublishing with submissions → `409 HAS_SUBMISSIONS`) |
| DELETE | `/assignments/{assignment_id}` | instructor/admin | Delete; `409 HAS_SUBMISSIONS` if anyone submitted |
| POST | `/assignments/{assignment_id}/archive` · `/unarchive` | instructor/admin | Hide from students and dashboards, keep grades |
| POST | `/assignments/{assignment_id}/start` | enrolled student | Create/open my working copy of the starter notebook |
| PUT | `/assignments/{assignment_id}/rubric` | instructor/admin | Upsert rubric + criteria |
| GET | `/assignments/{assignment_id}/rubric` | member | Read (students get labels/max only) |

Create assignment:

```json
{ "title": "Iris selection", "exercise_slug": "pandas-select-iris",
  "kind": "practice", "due_at": "2026-12-01T23:59:00Z",
  "max_points": 100, "weight": 1, "allow_late": true,
  "late_penalty_pct": 10, "is_published": true,
  "publish_at": "2026-11-25T08:00:00Z", "topic": "Week 3",
  "starter_notebook_id": "…" }
```

A student sees an assignment when it is published, not archived and past
`publish_at`. `starter_notebook_id` is one of the instructor's notebooks; it is
snapshotted immutably and each student's copy has outputs cleared.

Rubric upsert:

```json
{ "title": "Iris rubric",
  "criteria": [
    { "key": "filter", "label": "Correct filter", "max_points": 40, "position": 1 },
    { "key": "derive", "label": "Derived column", "max_points": 40, "position": 2 },
    { "key": "style",  "label": "Readable code",  "max_points": 20, "position": 3 }
  ] }
```

A rubric that already has grades attached cannot add or remove criteria; it can
only update labels, descriptions and maxima in place.

`POST /courses/{id}/assignments` accepts an optional `rubric: { title,
criteria: [{ key, label, description?, max_points }] }`, created in the same
transaction. Total marks (`max_points`) is the sum of the criteria; an
explicit `max_points` that differs is `409 RUBRIC_TOTAL_MISMATCH`. Without a
rubric a single "Overall" criterion worth `max_points` is created. While no
grades exist, `PUT …/rubric` keeps `max_points` equal to the rubric total.

## Submissions and grading

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/assignments/{id}/submissions` | enrolled student | Submit a notebook snapshot |
| POST | `/assignments/{id}/submissions/upload` | enrolled student | Turn in an uploaded `.ipynb` (`{file_name, notebook}`); no notebook server needed |
| GET | `/assignments/{id}/submissions` | staff | Review queue (`status`, `late`, `cursor`) |
| GET | `/submissions/{id}` | owner or staff | Submission detail |
| GET | `/submissions/{id}/notebook` | owner or staff | Immutable snapshot document (`ETag`, immutable caching; `?download=1` for an attachment) |
| POST | `/submissions/{id}/grade` | staff | Save a grade revision; `release: false` keeps it a draft (rate limited) |
| POST | `/submissions/{id}/return` | staff | Return the latest draft to the student |
| POST | `/assignments/{id}/return` | staff | Return every draft for the assignment → `{returned}` |
| GET | `/submissions/{id}/grades` | owner or staff | Revisions, newest first (owners: released only) |
| GET | `/me/grades` | student | Returned grades with feedback (`course_id` optional) |

Submit: `{ "notebook_id": "…" }` → `201 SubmissionOut`. Late submissions are
flagged when `allow_late` is true and rejected with `409 ASSIGNMENT_CLOSED`
otherwise. Each attempt creates a new immutable `submission` notebook version.

`GET /submissions/{id}` returns the submission, snapshot metadata, the latest
grade revision and the rubric (criterion descriptions are hidden from students).

Grade:

```json
{ "criteria": [
    { "criterion_id": "…", "points": 38, "comment": "Misses .copy()" },
    { "criterion_id": "…", "points": 40, "comment": "" },
    { "criterion_id": "…", "points": 18, "comment": "Add spacing" }
  ],
  "feedback": "Nice work overall.",
  "final_score": null,
  "override_reason": null,
  "release": false }
```

Every criterion must be scored exactly once and within `[0, max_points]`.
A regrade inserts a new revision; earlier revisions are never overwritten.
`final_score: null` uses the rubric total; a different value requires
`override_reason` (`409 OVERRIDE_REASON_REQUIRED`), which is stored per revision.

**Draft → return (ADR-010).** `release` defaults to `true` (publish on save, the
original behaviour). With `release: false` the revision is a staff-only draft:
students keep seeing their last returned grade and the status `submitted`/`graded`
they saw before. Returning sets `released_at`, updates the student-visible
score and sends an in-app notification. Staff `status` values are
`submitted | graded` (unreturned draft) `| returned`; the review queue accepts
`status=draft`.

`POST /submissions/{id}/open-copy` (course staff): copies the submitted
snapshot into the caller's own notebook workspace (idempotent per
submission) and returns `{ notebook_id, title, url, created }` so the teacher
can run every cell in JupyterLab. The student's notebook is never modified.

## Course stream

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/courses/{id}/posts` | member | Feed: pinned first, newest first (`kind`, `cursor`, `limit`) |
| POST | `/courses/{id}/posts` | staff (instructor or TA) | Announcement or material |
| GET / PATCH / DELETE | `/posts/{id}` | member / author or instructor | Read, edit, soft-delete |
| POST | `/posts/{id}/read` | member | Mark read (idempotent) |
| GET | `/posts/{id}/readers` | staff | Read receipts: `{read[], unread[]}` |

```json
{ "kind": "material", "title": "Week 1 resources", "body": "Markdown…",
  "topic": "Week 1", "is_pinned": false, "status": "published",
  "publish_at": null,
  "attachments": [
    { "kind": "link", "target": "https://pandas.pydata.org/docs/" },
    { "kind": "dataset", "target": "iris" },
    { "kind": "lesson", "target": "intro-to-pandas" },
    { "kind": "exercise", "target": "pandas-select-iris" },
    { "kind": "assignment", "target": "<assignment id>" } ] }
```

Links must be `http(s)`. The only file type accepted anywhere is **`.ipynb`**.

**Notebook attachments.** Staff first upload the notebook, then reference it:

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/courses/{id}/notebook-uploads` | staff | `{file_name, notebook}` → `{sha256, file_name, size_bytes, cells}` |
| GET | `/posts/{id}/attachments/{attachment_id}/notebook` | member | Download the `.ipynb` (`application/x-ipynb+json`) |
| POST | `/posts/{id}/attachments/{attachment_id}/copy` | member | Copy into my notebook workspace (idempotent) → `{notebook_id, url}` |

Attach with `{ "kind": "notebook", "target": "<sha256>", "label": "week1.ipynb" }`.
Uploads must end in `.ipynb`, be valid nbformat 4 JSON and be at most 5 MB
(`OPENCE_NOTEBOOK_UPLOAD_MAX_BYTES`); otherwise `422 NOT_A_NOTEBOOK`,
`422 INVALID_NOTEBOOK` or `413 NOTEBOOK_TOO_LARGE`. Other file types are rejected.
Students see published posts whose `publish_at` has passed; staff also see
drafts and scheduled posts. The stream is one-way (no comments, ADR-010).

## Notifications and personal views

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/me/notifications` | authenticated | Inbox (`unread`, `cursor`, `limit`) |
| GET | `/me/notifications/count` | authenticated | `{unread}`; polled by the UI |
| POST | `/me/notifications/read` | authenticated | `{ids?}`; no ids marks all read |
| GET | `/me/home` | authenticated | Student home: due soon, latest posts, recent feedback |
| GET | `/teaching/queue` | staff | Ungraded and draft counts across my classes |

`GET /me` and the login response include
`teaching: {is_teacher, staff_course_count, student_course_count, can_create_courses}`.

## Analytics

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/analytics/me?course_id=` | student | Personal dashboard |
| GET | `/analytics/courses/{id}?assignment_id=&from=&to=` | staff | Class dashboard |
| GET | `/analytics/courses/{id}/students/{user_id}` | staff or self | Drill-down |
| GET | `/analytics/courses/{id}/export.csv` | staff | CSV roster export |
| GET | `/analytics/me/learning?days=` | any user | Learner dashboard: KPIs, activity calendar, streaks, minutes per week, module progress, practice by topic, score trend, next lesson |
| GET | `/analytics/courses/{id}/insights?assignment_id=` | staff | Funnel, submissions timeline + due dates, per-student score points, criterion mastery with weakest students, scores vs lesson completion, book-track heatmap |

Student dashboard: completion counts, latest/best/average scores with trend,
per-criterion mastery, idle-capped time on task, late/ungraded counts and a
per-assignment table.

Teacher dashboard: summary (students, completion rate, class average, late
rate, ungraded queue), per-assignment submitted/graded counts and score
distribution, class criterion averages, and a paginated roster. Everything is
computed on demand from the normalized tables.

## Operations

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Liveness |
| GET | `/ready` | Readiness (checks the database) |
| GET | `/metrics` | Prometheus metrics |
| GET | `/config` | Non-secret runtime facts for the UI |

## Rate limits

`server/start`, `notebooks/{id}/open`, lesson launch and practice attempt
start are limited per user; evaluation is limited more tightly. Limits are
configured by `OPENCE_RATE_LIMIT_*` and applied per backend process (see
`docs/TECHNICAL_DECISIONS.md`).

## Autograder (ADR-013)

Staff endpoints (course staff on the assignment's course):

| Method & path | Purpose |
|---|---|
| `GET /assignments/{id}/autograder` | mode, active spec, latest draft, stale reasons, solution |
| `PUT /assignments/{id}/autograder` | save a new draft spec version |
| `POST /assignments/{id}/autograder/solution` | attach a solution notebook (`{file_name, notebook}`) |
| `POST /assignments/{id}/autograder/generate` | propose checks from the solution (job) |
| `POST /assignments/{id}/autograder/verify` | build the reference bundle and verify (job) |
| `GET /assignments/{id}/autograder/tasks/{task_id}` | job status + report/proposal |
| `POST /assignments/{id}/autograder/apply-rubric` | apply the rubric proposal |
| `POST /assignments/{id}/autograder/rerun` | re-run the latest attempts |
| `GET /assignments/{id}/autograder/stats` | per-check pass rates |
| `POST /submissions/{id}/autograde` | grade one submission now |
| `GET /submissions/{id}/autograde` | latest run (filtered for students) |

`PATCH /assignments/{id}` accepts `autograde_mode` (`off|review|auto_release`).

Error codes: `SPEC_INVALID`, `SPEC_DUPLICATE_CHECK_ID`, `SPEC_UNKNOWN_CRITERION`,
`SPEC_EMPTY_CRITERION`, `SPEC_TOO_LARGE`, `SPEC_BAD_NAME`, `SPEC_BAD_REGEX`,
`SPEC_UNKNOWN_DATASET`, `SPEC_BAD_ASSERT`, `AUTO_RELEASE_NEEDS_FULL_COVERAGE`,
`AUTOGRADER_NOT_VERIFIED`, `NO_SPEC`, `NO_SOLUTION`, `TASK_IN_PROGRESS`,
`RUN_IN_PROGRESS`, `TRY_NOT_AVAILABLE`.
