# Implementation Plan: Automatic Grading of .ipynb Submissions

| | |
|---|---|
| **Status** | Approved for implementation. Nothing in this plan exists in the code yet. |
| **Baseline** | Branch `feature/interactive-learning` (17 commits ahead of `main`). Alembic head `b9c0d1e2f3a4`. |
| **Audience** | The developer implementing the feature. This plan assumes you know Python, FastAPI, SQLAlchemy and React, but not this codebase. |
| **Related** | ADR-009 (notebook state and manual grading), ADR-010 (teacher experience), ADR-011 (observability, CI/CD), ADR-012 (in-browser execution). This feature adds **ADR-013**. |

**Goal.** A teacher posts a notebook exercise: a 5-minute weekly sheet, a lab or a project. Every `.ipynb` a student turns in is graded automatically against the assignment's rubric, whether it was made in the OpenCS workspace, uploaded from a laptop, or written in Colab, Kaggle or a local Jupyter.

- The teacher reviews the result, scores what needs human judgement, and returns it.
- Setting up grading must **not** require writing tests by hand: the teacher supplies a **solution notebook** and the system **proposes the checks**.
- A ready-made **demo assignment with graded demo submissions** ships with the feature, so it can be shown live without any setup.

---

## Table of contents

1. [How to use this document](#1-how-to-use-this-document)
2. [What exists today (verified)](#2-what-exists-today-verified)
3. [Requirements and non-goals](#3-requirements-and-non-goals)
4. [Decisions (defaults chosen)](#4-decisions-defaults-chosen)
5. [Architecture and flows](#5-architecture-and-flows)
6. [Runner v2: the in-sandbox program](#6-runner-v2-the-in-sandbox-program)
7. [Check kinds: exact semantics](#7-check-kinds-exact-semantics)
8. [Value comparison rules](#8-value-comparison-rules)
9. [Scoring algorithm](#9-scoring-algorithm)
10. [The grading spec (schema and validation)](#10-the-grading-spec-schema-and-validation)
11. [Generate checks from a solution](#11-generate-checks-from-a-solution)
12. [Verify gate](#12-verify-gate)
13. [Data model and migration](#13-data-model-and-migration)
14. [Backend services, jobs and state machines](#14-backend-services-jobs-and-state-machines)
15. [Interaction with existing grading](#15-interaction-with-existing-grading)
16. [HTTP API](#16-http-api)
17. [Frontend](#17-frontend)
18. [Sandbox, infrastructure and security](#18-sandbox-infrastructure-and-security)
19. [Configuration and observability](#19-configuration-and-observability)
20. [Demo pack](#20-demo-pack)
21. [Edge-case catalogue](#21-edge-case-catalogue)
22. [Testing plan](#22-testing-plan)
23. [Stages, tasks and acceptance criteria](#23-stages-tasks-and-acceptance-criteria)
24. [Effort, risks and open questions](#24-effort-risks-and-open-questions)

---

## 1. How to use this document

### 1.1 Getting the code running

```bash
git clone https://github.com/Jas-thinks/opencs-labs.git && cd opencs-labs
git checkout feature/interactive-learning        # or main, once it has been merged
git checkout -b feature/autograder

make install            # backend venv + frontend node_modules
make notebook-venv      # .venv-notebook: the pinned analytics stack (pandas, matplotlib, pyarrow, ...)
make fetch-datasets     # downloads + verifies the course datasets into datasets/serving
python scripts/fetch_book_datasets.py            # the 6 book-track datasets (optional for this feature)
make migrate && make seed
OPENCE_GRADER=local OPENCE_LOCAL_NOTEBOOK_PYTHON=$PWD/.venv-notebook/bin/python make backend   # :8000
make frontend           # :5173 (proxies /api to :8000)
```

- **Accounts after `make seed`:** `instructor@opencs.local`, `ta@opencs.local`, `student@opencs.local`, `student2@opencs.local`, `admin@opencs.local`. Every password is `opencs-demo`.
- **Sandbox modes:**
  - `OPENCE_GRADER=local` runs student code as a host subprocess with **no isolation**. Use it only for development.
  - `OPENCE_GRADER=docker` needs `make build-image` and a running Docker daemon. It is closest to production.
- **Tests:**
  - `make test` runs the backend (pytest) and frontend (vitest) suites.
  - The runner tests added by this plan run in the notebook environment through a new `make test-autograde-runner` target (Stage 1).

### 1.2 Conventions to follow (already in the codebase)

- **Errors:**
  - Raise `app.core.errors` types (`NotFound`, `Forbidden`, `Conflict(code, message, details)`, `UpstreamUnavailable`). The API returns `{error: {code, message, details}}`.
  - New error codes are `UPPER_SNAKE` and listed in `docs/API.md`.
- **Permissions:**
  - Use `require_course_staff(db, user, course_id)` and `course_role(db, user, course_id)` from `app/courses/permissions.py`.
  - Never trust a client-supplied course id; derive it from the assignment.
- **Transactions:**
  - Services commit; routers don't.
  - Jobs are enqueued with `app.core.jobs.enqueue(db, kind, payload)` **inside the same transaction** as the change that needs them (outbox pattern).
- **Migrations:**
  - Additive only: new tables and new nullable or defaulted columns.
  - Every migration has a working `downgrade()`.
  - `backend/tests/test_migrations.py` must keep passing (upgrade → downgrade → upgrade on SQLite).
- **Time:** use `app.core.time.now_utc()` and `ensure_utc()`. Never use naive datetimes.
- **Frontend:**
  - API calls go through `api` in `frontend/src/api/client.ts`.
  - Types go in `frontend/src/api/types.ts`.
  - Charts use Recharts, lazy-loaded, with `isAnimationActive={false}` and the `VIZ` palette in `features/grading/LearnerCharts.tsx`.
- **Must not change:** the "Open in Notebook" flow (`POST /learning/lessons/{slug}/launch` and the notebook launch UI) and the practice grader contract (`notebook-image/grade_runner.py`, `integrations/grader.py` `NotebookGrader.evaluate`). The autograder is **additive**.

### 1.3 Definition of done (every stage)

1. All new code has tests. `make test` and the new runner tests pass, and the CI workflow (`.github/workflows/ci.yml`) is green.
2. Every acceptance criterion of the stage (§23) is demonstrated: a screenshot, or a test name for each one.
3. `docs/API.md` is updated for new endpoints and error codes. ADR-013 is updated whenever a decision changes.
4. No secrets, no `*.pdf`, and nothing under `deploy/distributed/build/` or `deploy/distributed/secrets/` is committed.
5. One PR per stage (or per sub-stage when it grows past about 1,500 changed lines), merged into `feature/autograder`.

---

## 2. What exists today (verified)

| Area | Current state (file) | Implication for this feature |
|---|---|---|
| **Practice grader runner** | `notebook-image/grade_runner.py`. Takes `notebook.json` + `checks.json`, runs every code cell top to bottom in one namespace, then runs assertion checks in the same namespace. Writes a single result line `###OPENCE_RESULT###{json}` to a private dup of stdout. Line magics become `pass`; `%%` cells are skipped. Per-check and total deadlines use `SIGALRM`, through a `DeadlineExceeded(BaseException)`. | **If any cell raises, every check fails** (message: "notebook execution failed before the checks could run"), so there is no partial credit. Checks share the student namespace, so they can be tampered with. Keep this file unchanged; build v2 next to it. |
| **Sandbox strategies** | `backend/app/integrations/grader.py`: `DockerSandbox` (`--network none`, memory/CPU/pids limits, `--cap-drop ALL`, read-only datasets), `KubernetesSandbox` (batch Job, ConfigMap inputs), `LocalSandbox` (host subprocess, **no isolation**). Staging dir via `OPENCE_GRADER_STAGING_DIR`. | Reuse the strategies. Generalise "stage files → run a command → read the result line" so v2 can use the same sandboxes. |
| **Practice usage** | `PracticeService.evaluate` / `submit_sandbox` call `NotebookGrader.evaluate` **synchronously inside the HTTP request** (`backend/app/practice/service.py:312,372`). | The autograder must be asynchronous (job queue) because there are many submissions per deadline. |
| **Assignments** | `backend/app/grading/models.py`: `Assignment` (with an optional `exercise_id`), `Rubric`, `RubricCriterion(key, label, max_points, position)`, `Submission(attempt_number, status, is_late, auto_score, final_score, score_source)`, `SubmissionGrade` (append-only revisions; `released_at` NULL = staff-only draft), `GradeCriterionScore`. | `Submission.auto_score` and `score_source` **exist but are unused** (only `"none"` and `"manual"` are ever written). ADR-009 already says "automated scores are retained and a TA may override them". |
| **Turning work in** | `GradingService.submit` (workspace snapshot) and `submit_upload` (uploaded `.ipynb`, stored as an immutable `NotebookVersion(kind="submission")` on a hidden `Notebook(kind="upload")`). Both end in `_record_submission`, which **commits**. | The enqueue must move *into* that transaction (add the job before the commit). |
| **Upload validation** | `backend/app/notebooks/uploads.py` → `ipynb.validate_document`. Only **nbformat 4** is accepted; size limit `notebook_upload_max_bytes` = 5 MiB; JSON and nbformat schema validated (cell ids normalised). | nbformat 3 is rejected today. This plan converts it (§21, F-03). |
| **Snapshot storage** | `NotebookVersionService` + `DbSnapshotStore` (content-addressed `notebook_blobs` in the DB). | Load a submission document with `SnapshotStore.get(version.blob_sha256)`. |
| **Job queue** | `backend/app/core/jobs.py`: `jobs` table (outbox). `JobWorker` claims **one job at a time, oldest first** (`FOR UPDATE SKIP LOCKED` on Postgres). `job_worker_loop` runs `worker.drain()` in a thread every `job_worker_interval_seconds` (15 s). Stuck jobs are re-queued after `job_stuck_seconds` (600 s). Retries back off exponentially up to `job_max_attempts` (5). | A 2-minute grading job would block notifications. Grading needs **its own worker pool and claim filter**, and a **heartbeat** so a long run is not reclaimed (and run twice) at 600 s. |
| **Where workers run (cluster)** | `deploy/distributed/render.py`: `OPENCE_BACKGROUND_WORKERS_ENABLED` is true only on **ctl** (`worker.env`). APIs and the worker set `OPENCE_GRADER=local` with `OPENCE_LOCAL_NOTEBOOK_PYTHON={ROOT}/nb-venv/bin/python`. Every node is 1 CPU / 512 MiB. | Grading runs on **ctl** by default. Isolation is weak on these containers; Stage 0 probes what is possible (§18). |
| **Grading UI** | `frontend/src/features/grading/GradingWorkspace.tsx` (submission list, notebook view with "Run in browser", rubric `GradeForm`), `features/classes/AssignmentEditor.tsx` + `RubricBuilder.tsx`, `AssignmentDetail.tsx` (student view), `TeachingPage.tsx` / `InsightsCharts.tsx`. | Add panels; don't restructure. |
| **Late work** | `late_penalty_pct` is stored and shown but **never applied** to a score. | §15.5 defines how auto grading applies it. |
| **Rubric lock** | `GradingService._has_grades` returns true if *any* `SubmissionGrade` exists; `upsert_rubric` then refuses structural edits. | Unreleased auto drafts must **not** lock the rubric (§15.3). |
| **Analytics** | Student-facing and insight queries filter `SubmissionGrade.released_at IS NOT NULL` (`analytics/service.py:126`, `teaching/service.py:256`). | Unreleased auto drafts stay invisible to students automatically. Re-check every grade query you touch. |
| **Users** | `User(role, password_hash nullable, is_active)`. Login requires `is_active` and a password. | A system user `autograder@opencs.local` with `is_active=False` and `password_hash=None` can never log in. |

---

## 3. Requirements and non-goals

### 3.1 Functional requirements

| ID | Requirement |
|---|---|
| R1 | Any assignment can turn on auto-grading. Every submission (workspace or upload, every attempt) is then graded automatically without blocking the submit request. |
| R2 | Grading works for **all .ipynb submissions**: the formats and behaviours in §21 F-xx and X-xx. A broken question never zeroes the other questions. |
| R3 | Answer types: variable value, DataFrame/Series/array, function behaviour (including hidden inputs), last expression of a question, printed output, matplotlib/pandas/seaborn charts, code-structure rules, written answers (manual), whole-notebook health, and custom Python asserts. |
| R4 | Auto points map onto **rubric criteria**. Criteria can be auto, manual, or mixed across the rubric. |
| R5 | The teacher sets up grading by providing a **solution notebook**. The system proposes sections, criteria and checks, and the teacher can accept them with no edits. Hand-written Python is optional. |
| R6 | A **Verify** gate proves the checks: the solution gets full marks, the untouched starter gets ≈0, results are repeatable, and the run fits in the time limit. |
| R7 | The teacher sees evidence per submission (per check: pass/fail, reason, expected vs got; per cell: ok, error or timeout), can re-run, and can accept the result into the rubric form. |
| R8 | Two modes per assignment: **review** (auto result is a staff-only draft) and **auto-release** (returned immediately when every criterion is automatic). |
| R9 | Students see an auto-grading status after submitting, optionally run **sample checks** before submitting, and see per-check feedback after release, according to the visibility policy. |
| R10 | Insights show pass rates per check and per criterion. |
| R11 | Specs can be reused: copy from another assignment, or import from the linked practice exercise. |
| R12 | A demo pack creates a fully graded demo assignment with one command (§20). |

### 3.2 Non-functional requirements

| ID | Requirement | Target |
|---|---|---|
| N1 | Submit latency is unaffected | Submit p95 increases by < 20 ms (one extra INSERT). |
| N2 | Time to auto result, small sheet, empty queue | ≤ 30 s from submit. |
| N3 | Throughput on the cluster | 60 submissions of the demo sheet graded in ≤ 15 min with 1 worker on ctl. |
| N4 | Determinism | The same submission, spec version and image give an identical result (§12 checks this). |
| N5 | Isolation | Student code cannot read secrets, use the network, or change another student's result (§18 lists what is guaranteed per sandbox mode). |
| N6 | Memory | The student process is capped (default 384 MiB on the cluster). The judge needs < 120 MiB. |
| N7 | Observability | Metrics and alerts per §19. Every run is auditable (stored inputs: spec version, runner version, sandbox mode). |
| N8 | Accessibility | Status is never shown by colour alone. Diff tables are keyboard navigable. |

### 3.3 Non-goals (explicitly out of scope)

- AI/LLM grading of written answers, plagiarism detection, and non-Python kernels (R/Julia get a clear "not supported" result).
- Grading interactive widgets, plotly/altair/bokeh charts, or anything that needs a GPU, internet or a database server.
- Changing the practice grader, Open in Notebook, or the Pyodide runtime.

---

## 4. Decisions (defaults chosen)

These defaults are chosen. To change one, update this table and ADR-013 before writing code that depends on it.

| # | Decision | Chosen default | Why |
|---|---|---|---|
| D1 | How checks are authored | Generated from a solution notebook into an editable check list. Copy-from and import-from-exercise are available. Python asserts are an "advanced" option. | Requirement R5. Teachers already have solutions. |
| D2 | What happens to the auto result | Per assignment: `off` (default for existing assignments), `review` (default when the teacher enables grading), `auto_release` (allowed only if every rubric criterion is automatic). | Keeps a human in the loop unless the teacher opts out. |
| D3 | Author of auto grades | System user `autograder@opencs.local` (`role="system"`, inactive, no password) plus a new `submission_grades.source` column. | `graded_by` stays NOT NULL and auditable. |
| D4 | Student feedback before the deadline | "Check my work" runs **sample** checks only, rate-limited, never stored as a submission. | Formative feedback without leaking hidden checks. |
| D5 | Where grading runs on the cluster | A dedicated grading worker on **ctl**. Use the strongest sandbox Stage 0 finds: `docker`, then `bwrap` (unprivileged namespaces), then `rlimit`. The API nodes never run student code once this ships. | API nodes hold the DB credentials and serve users. |
| D6 | Execution semantics | Top to bottom, **continue after errors**, snapshot answers at the end of each section. Stored outputs are **never** trusted for scoring; they are only used for warnings. | Matches "Restart & Run All". Gives partial credit. |
| D7 | Late penalty | `review` mode: shown, and applied with one click ("Apply late penalty"). `auto_release` mode: applied automatically through the existing final-score override, with the reason "Late penalty N%". | Consistent with manual grading today. Auto-release has no human to click. |
| D8 | Demo submissions | Seed accounts plus six labelled demo students. Submissions for other enrolled (real) students are created **only** with `--include-enrolled`. | Never put fabricated work in a real student's account by default. |
| D9 | Re-grading after the spec changes | Never automatic. Results graded under an older spec show a "Spec changed" badge, and a one-click "Re-run" is offered. Released grades only change through a new revision. | Grades must not change silently. |
| D10 | Which attempt counts | Every attempt is graded. The teacher's list and "Re-run all" target the **latest attempt per student** (`all_attempts=true` is optional). Queued runs of superseded attempts are cancelled. | Saves capacity. Matches how the list already shows the latest attempt. |
| D11 | Spec used by a run | The **active verified spec at the moment the run starts**. Its id is stored on the run. | Always the newest correct spec. Fully auditable. |
| D12 | Notebook text normalisation | Use IPython's `TransformerManager` (installed in the notebook environment) with a stub `get_ipython()`. Fall back to the v1 line-based rules if IPython can't be imported. | Handles every magic and `?`/`!` form correctly. |

---

## 5. Architecture and flows

### 5.1 Components

```
 browser ──► API (FastAPI)                                   ctl node
            │  GradingService.submit / submit_upload           │
            │    └─ INSERT submission + autograde_run(queued)  │
            │       + job(kind=autograde_submission)  ── one transaction
            │                                                  ▼
            │                                   GradingWorkerPool (N threads, claims only autograde_* jobs)
            │                                     └─ AutogradeService.execute_run(run_id)
            │                                          ├─ load submission doc, spec, reference bundle
            │                                          ├─ Sandbox.run(staging)  ──►  runner v2 (judge ⇄ student)
            │                                          ├─ parse result → store run (results, cells, notes)
            │                                          └─ create draft grade / release (policy) + notify
            ▼
 browser polls GET /submissions/{id}/autograde (2 s → 10 s backoff)
```

### 5.2 Flow A: student submits

1. `POST /assignments/{id}/submissions` or `/submissions/upload` → the existing validation.
2. `_record_submission(...)`, changed to: add the `Submission`, then call `AutogradeService.on_submission(submission)` **before** `commit()`. If the assignment's `autograde_mode != "off"` and an **active verified spec** exists:
   - Cancel queued (not running) runs of this student's older attempts (`status=cancelled`, `cancel_reason="superseded"`).
   - Insert `AutogradeRun(status="queued", trigger="submit", submission_id, assignment_id, user_id, notebook_version_id)`.
   - Enqueue a job `autograde_submission {run_id}` with `priority=10`.
3. Commit. Return `SubmissionOut` with the new `autograde` summary (`status: "queued"`).
4. If the mode is on but no verified spec exists, nothing is enqueued and `autograde.status = "not_configured"` is returned (staff-only visibility).

### 5.3 Flow B: a grading run executes

1. A worker thread claims the job (`kind LIKE 'autograde_%'`, ordered by `priority`, then `run_at`), sets the run to `running`, `started_at=now`, `attempt += 1`, and starts the heartbeat (§14.4).
2. It resolves the spec: the active verified spec of the assignment. If there is none, the run becomes `cancelled` (reason `spec_missing`).
3. It loads the reference bundle (§13.1, `autograde_blobs`). On a miss it rebuilds the bundle (runs the solution in the sandbox) and caches it.
4. It stages the inputs (§6.2) and calls `Sandbox.run(staging, command=AUTOGRADE_COMMAND)`.
5. It parses the result line. A missing or invalid line means a `platform` failure (§14.3). A valid line means `done`.
6. It scores (§9) and stores the run: `score`, `max_score`, `results`, `cells`, `notes`, `duration_s`, `runner_version`, `sandbox`.
7. It applies the grade policy (§15.2): an auto draft revision, auto-release, or "store only". It updates `Submission.auto_score`, `auto_max_score` and `score_source`.
8. It commits, stops the heartbeat, and marks the job done.

### 5.4 Flow C: teacher sets up auto-grading

1. AssignmentEditor → "Auto-grading" → upload or choose a solution → `POST …/autograder/solution` (stores a `NotebookVersion(kind="manual")` on a hidden staff notebook with `kind="solution"`).
2. `POST …/autograder/generate` enqueues `autograde_generate` (priority 5) and returns a `task_id`. The UI polls `GET …/autograder/tasks/{task_id}`.
3. The worker runs the starter and the solution in **probe mode** (§11.1), proposes sections, criteria and checks, and stores a **draft spec** plus a `rubric_proposal`.
4. The teacher edits the checks and accepts the rubric proposal (applied only while the rubric is unlocked, §15.3), then saves (`PUT …/autograder` creates a new draft version).
5. `POST …/autograder/verify` enqueues `autograde_verify` (priority 5). The worker builds the reference bundle and runs the gate (§12). Pass → spec `verified` and active. Fail → report shown, spec stays `draft`.
6. The teacher picks the mode (`review` or `auto_release`) → `PATCH /assignments/{id}` with `autograde_mode`.
7. If submissions already exist, the UI offers "Grade the N existing submissions" → `POST …/autograder/rerun`.

### 5.5 Flow D: teacher reviews

1. The submission list shows status chips and auto scores.
2. Opening a submission shows the Autograder panel (`GET /submissions/{id}/autograde`).
3. "Accept into rubric" pre-fills `GradeForm`: auto criteria get points plus a generated comment, manual criteria stay empty. The teacher completes them and saves through the existing `POST /submissions/{id}/grades`, with the new optional field `from_autograde_run_id`, so the revision gets `source="auto+manual"`.
4. Return → the existing release flow and notification.

### 5.6 Flow E: student "Check my work"

1. `POST /assignments/{id}/autograder/try` (body: `{notebook_id}` or multipart upload). It is rate-limited and enqueues `autograde_try` (priority 20). The run has `trigger="try"` and **no** `submission_id`.
2. The student polls `GET /autograde/runs/{run_id}`. The result is filtered to **sample** checks only. Try runs are pruned after 7 days by the maintenance job `prune_autograde_try_runs`.

---

## 6. Runner v2: the in-sandbox program

### 6.1 Package layout (new; `grade_runner.py` stays untouched)

```
notebook-image/autograde/
  __init__.py          RUNNER_VERSION = "2.0.0"
  __main__.py          `python -I -m autograde <mode> <staging>`; modes: grade | reference | probe
  judge.py             parent process: reads+deletes secrets, spawns student, evaluates, prints result line
  student.py           child process: executes the notebook, exports values, calls functions
  normalize.py         nbformat handling, kernel detection, source transforms (IPython TransformerManager)
  sections.py          section detection (tags / headings / comments), cell→section map
  ipython_shim.py      stub get_ipython(), display(), magics table
  guards.py            input(), network, exit, seeds, env, resource limits, output caps
  resolver.py          data-file resolver (open / pandas / numpy patches)
  exporters.py         safe export: JSON / Arrow IPC / .npy; figure summariser
  checks/              one module per check kind (value, section_value, function, output, figure, code, runs, answered, assert_)
  compare.py           value comparison rules (§8) and diff builders
  result.py            result JSON schema + writer (private fd)
  tests/               runner unit tests + the notebook zoo (see §22)
```

Packaging:
- The Docker image copies `notebook-image/autograde/` to `/opt/opencs/autograde/` and puts `/opt/opencs` on `PYTHONPATH` for the runner command only.
- The local and bwrap modes run `{nb-venv}/bin/python -I -m autograde`, with `cwd` set to the parent of the package (`settings.autograde_runner_dir`).
- `-I` (isolated mode) ignores `PYTHONPATH`, the user site and the script directory, so a student-written `pandas.py` in the working directory cannot shadow imports. The judge inserts the package root into `sys.path[0]` explicitly.

### 6.2 Staging layout (created by the backend, per run)

```
<staging>/                       (rw for the sandbox; deleted by the backend afterwards)
  spec.json                      compiled runner spec (§10.4) — judge reads then DELETES before spawning student
  reference.zip                  reference bundle (grade mode only) — judge reads then DELETES
  submission.ipynb               the document to grade (probe/reference: the solution or starter)
  run/                           student cwd (empty; dataset files symlinked by basename, §6.8)
  out/                           student → judge exports (created by judge, 0700)
  home/                          HOME for the student process
datasets → mounted read-only at /opt/opencs/datasets (docker/k8s) or settings.dataset_serving_dir (local/bwrap)
```

### 6.3 Process model

```
judge (python -I -m autograde grade /work)
 ├─ 1. open private result fd (dup of fd 1), point fd 1 → fd 2
 ├─ 2. read spec.json + reference.zip into memory, then unlink both
 ├─ 3. normalise submission.ipynb (§6.5), detect sections (§6.6)
 ├─ 4. spawn student: [sys.executable, -I, -m, autograde.student] with
 │       stdin = pipe (judge → student: control messages, JSON lines)
 │       stdout = pipe (student → judge: progress JSON lines, capped)
 │       stderr = file out/student.stderr (capped 256 KiB)
 │       cwd = run/, env = scrubbed (§6.9), start_new_session=True (own process group)
 │       preexec: resource limits (§18.3); setuid/setgid to the student uid when the judge runs as root (docker)
 ├─ 5. send {"type":"plan", cells, sections, exports, guards, budgets}
 ├─ 6. watch: total-budget timer → SIGKILL the process group; collect progress lines
 ├─ 7. after "executed" message: send {"type":"calls", functions:[...hidden + example cases]}
 ├─ 8. wait for "done" or death; read exports from out/ (only files listed in progress messages; size-checked)
 ├─ 9. evaluate every check (§7) against reference (in memory) → per-check outcome
 └─10. write ONE line: ###OPENCE_AUTOGRADE###{result json} to the private fd; exit 0
```

- The judge **never imports student-produced Python objects**. It only reads JSON, Arrow IPC (`pyarrow.ipc.open_file`) and `.npy` with `allow_pickle=False`.
- The marker differs from v1 (`###OPENCE_AUTOGRADE###`), so the two parsers can never be confused.
- The judge exits non-zero only for its own internal errors. In that case it still prints a result line with `"status":"runner_error"` when possible.

### 6.4 Judge ⇄ student protocol (JSON lines)

| Direction | Message | Fields |
|---|---|---|
| J→S | `plan` | `cells: [{index, source, section}]` (already transformed), `exports: [{name, at}]` (at = section id or `"end"`), `capture_last_expr: [section ids]`, `figures: [section ids]`, `cell_timeout_s`, `seed`, `inputs: [str]` (queue for `input()`), `resolver: {files: {basename: path}}`, `assert_checks: [{id, code, at}]` |
| S→J | `cell` | `{index, status: ok\|error\|timeout\|syntax_error\|skipped, seconds, ename?, evalue?, tb?, stdout_bytes, note?}` emitted after each cell |
| S→J | `section` | `{id, exports: [{name, file, kind, status: ok\|missing\|unsupported\|too_large, type, note?}], last_expr?: {...}, figures_file?, stdout_file}` emitted at each section end |
| S→J | `executed` | `{cells_run, seconds}` |
| J→S | `calls` | `{calls: [{check_id, case_id, function, args_file}]}` (args serialised like exports) |
| S→J | `call` | `{check_id, case_id, status: ok\|error\|timeout\|missing, result_file?, ename?, evalue?}` |
| S→J | `asserts` | `[{id, passed, message}]` (only for `assert` checks; see §7.10 trust note) |
| S→J | `done` | `{}` then the student calls `os._exit(0)` (non-daemon threads can't block exit) |

Each message is ≤ 64 KiB, and the judge discards oversized lines with a note. The judge trusts **nothing** in student messages beyond their own answers (file names are checked against `out/` and an `^[a-z0-9_.-]+$` pattern).

### 6.5 Normalisation pipeline (judge, before execution)

1. **Parse.** `nbformat.reads(text, as_version=nbformat.NO_CONVERT)`.
   - On JSON error, the outcome is `invalid_notebook`. This can't happen for stored submissions (validated on upload) but must be handled.
2. **Version.**
   - v4.x is accepted.
   - v3 is converted with `nbformat.convert(nb, 4)`, with note `converted_from_v3`. Uploads are converted at upload time already (§21 F-03).
   - < 3 gives `unsupported_format`.
3. **Kernel and language.** Read `metadata.kernelspec.language`, `metadata.language_info.name` and `metadata.kernelspec.name`.
   - If any is present and not Python (`r`, `ir`, `julia`, `scala`, `sql`, ...), the outcome is `wrong_language` and every check gets `not_run` with the message "This assignment expects a Python notebook; this one is <lang>".
   - `python2` gives note `python2_notebook`; execution continues, and syntax errors will explain the rest.
   - Missing metadata means Python is assumed.
4. **Cells.**
   - Join list sources.
   - Drop outputs (they are never needed; the original stays in storage).
   - Keep `execution_count` for the order check.
   - Ignore `raw` cells.
   - Keep markdown for sections and `answered`.
5. **Limits.**
   - More than 2,000 cells, more than 200 KiB of source in one cell, or more than 2 MiB of code in total gives `too_large`. The run is `done` with every check `not_run` and a clear message.
6. **Out-of-order detection.**
   - Take the code cells whose stored `execution_count` is an int.
   - If those counts are not strictly increasing in document order, add note `out_of_order` with the first 5 offending cell indexes.
   - Used for warnings only.
7. **Unchanged-from-starter detection.**
   - Compute a SHA-256 of each normalised code cell's source (whitespace-trimmed).
   - If the multiset equals the starter's (the hash list is supplied in `spec.json`), add note `unchanged_from_starter`. The UI shows "Not attempted".
8. **Source transform (D12).**
   - Use `TransformerManager().transform_cell(src)` per code cell, then `compile()` to verify.
   - On a transform exception, fall back to v1 rules: full-line `%`/`!` → `pass` at the same indentation, and `%%` cells skipped.
   - Line numbers are preserved in both paths, because the transformer keeps line structure.

### 6.6 Section detection

1. **Default markers** (overridable in the spec, §10):
   - cell tag `^(q|question|ex|exercise|task|part)[-_ ]?(\d+[a-z]?)$` (case-insensitive) in `metadata.tags`;
   - markdown heading regex `^\s*#{1,6}\s*(?:Q|Question|Exercise|Ex\.?|Task|Problem|Part)\s*[-.:#]?\s*(\d+[a-z]?)\b` (case-insensitive, any line of the cell);
   - code comment on the cell's first non-blank line: `^\s*#\s*(?:Q|Question|Exercise|Task|Problem|Part)\s*[-.:#]?\s*(\d+[a-z]?)\b`.
2. **Precedence:** tag > markdown heading > code comment. The first marker for an id opens that section. A later duplicate marker for the same id is ignored (note `duplicate_section_marker`).
3. **Span:** a section runs from its marker cell to the cell before the next marker of a *different* id. Cells before the first marker form `_preamble`.
4. **Ids** are normalised to `q<number><letter?>`, so "Exercise 1a" and "Q1a" both become `q1a`.
5. **A section the spec needs but the notebook lacks** (the student deleted the heading): its exports and figures are taken at `end` instead, with note `section_not_found:<id>`. The checks still run, because the values may well be right.
6. **Sections in a different order** than the starter: no problem. Exports are taken at each section's own end.
7. **Nested headings** ("Q2" → "Part (a)") don't create sections unless they match the regex.
8. **Spec `sections: none`:** everything is one section, `_all`.

### 6.7 Student execution loop (student.py)

```
apply guards (§6.9) → build namespace {"__name__": "__main__", "__builtins__": builtins}
install ipython shim: get_ipython(), display(), IPython.display.display → recorder
seed random (random.seed, numpy.random.seed if importable, PYTHONHASHSEED=0 set in env)
for cell in plan.cells (document order):
    if cell.section starts: reset section stdout buffer; record open figure numbers
    if source empty after transform: status=skipped; continue
    try: code = compile(source, f"<cell {index}>", "exec")       # last Expr rewritten (below)
    except SyntaxError as e: emit cell(syntax_error, ...); continue
    with Deadline(cell_timeout):                                  # SIGALRM, BaseException, backup alarm
        try: exec(code, ns)                                       # stdout/stderr → per-cell capped buffers
        except DeadlineExceeded: emit cell(timeout); continue
        except SystemExit as e: emit cell(error, ename="SystemExit", note="exit_called"); continue
        except KeyboardInterrupt: emit cell(error, ename="KeyboardInterrupt"); continue
        except BaseException as e: emit cell(error, ename, evalue, tb=student frames only); continue
    emit cell(ok)
    if cell is last of its section: snapshot section (exports, last_expr, figures, stdout) → emit section
emit executed; then process calls; then asserts; flush; emit done; os._exit(0)
```

- **Last-expression capture.** If a section requests `capture_last_expr` and its last non-empty code cell ends in an `ast.Expr`, the cell's AST is rewritten to `__ag_last__ = <expr>` with locations copied, so line numbers are unchanged. The value is exported as `last_expr`.
  - Rewrites apply only to the last statement, and only when it's an expression that isn't a call to `print` or `display`, so the printed text is still captured.
  - A trailing `;` (Jupyter's "suppress output") still captures the value.
- **Tracebacks** keep only `<cell N>` frames, plus a one-line summary of library frames ("in pandas …"), reusing the logic in `pyodide.worker.ts::_short_traceback` (ported). `<work>` replaces staging paths.
- **NameError hint.** If the missing name is assigned in a *later* cell, set `note="defined_later:<cell index>"`. The UI then says "`x` is created in cell 12 but used in cell 5. Your notebook only worked because cells were run out of order".
- **Crash recovery.**
  - Exports are written per section as they happen.
  - If the student process dies (segfault, `os._exit`, OOM kill, total budget), the judge evaluates with what it has. Checks of sections that never finished get `not_run`, with reason `process_died` or `total_timeout` and the last cell index.

### 6.8 Data-file resolver (student process)

- **At start,** every file of the spec's datasets is symlinked into `run/` by basename, if that name is unambiguous. So `pd.read_csv("tips.csv")` works natively.
- **Patched functions:** `builtins.open`, `io.open`, `os.path.exists`, `os.path.isfile`, `pathlib.Path.open/exists/is_file/read_text/read_bytes`, `pandas.read_csv/read_table/read_excel/read_json/read_parquet/read_feather/read_fwf/read_pickle`*, `numpy.loadtxt/genfromtxt/load`*, `PIL.Image.open` (only if the module is imported).
  - Patching is lazy: an import hook patches pandas, numpy and PIL when they are first imported.
  - `read_pickle` and `np.load(allow_pickle=True)` of *student-provided* files are allowed (it's the student's own process). Dataset pickles are never shipped.
- **Mapping rules** for a path argument `p` (str, bytes or PathLike):
  1. If `p` exists, use it unchanged.
  2. If `p` is an `http(s)://` URL:
     - its basename matches a dataset file, or the URL equals a manifest `source_url` → map, note `url_mapped`;
     - otherwise raise `NetworkDisabledError("Internet access isn't available during grading. Load course data from its dataset path.")`.
  3. Otherwise take the basename: if `p` contains `\` or matches `^[A-Za-z]:`, use `PureWindowsPath(p).name`; else `PurePosixPath(p).name`. Match it case-insensitively against the dataset file index:
     - exactly one match → map, note `path_mapped: "<original>" → "<dataset>/<file>"`;
     - several matches → prefer the dataset listed first in the spec, note `path_ambiguous`;
     - none → leave `p` alone (the natural `FileNotFoundError`), with the message extended: "… is not one of this assignment's data files: tips.csv, …".
- **Writes** (`open(p, "w")`, `to_csv`) are never mapped. They go to `run/` or `/tmp` (both writable), so reading your own written file works.
- Mapping applies to **student cells only**. The judge never reads student paths.

### 6.9 Guards and environment (student process)

| Concern | Behaviour |
|---|---|
| Environment | Scrubbed: `HOME=<staging>/home`, `TMPDIR=/tmp`, `MPLBACKEND=Agg`, `PYTHONHASHSEED=0`, `PYTHONDONTWRITEBYTECODE=1`, `OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, `MKL_NUM_THREADS=1`, `NUMEXPR_MAX_THREADS=1`, `TZ=UTC`, `LANG=C.UTF-8`, `PATH=/usr/bin:/bin`. **No** `OPENCE_*`, DB URLs, tokens, proxies or `JUPYTERHUB_*`. |
| `input()` | Returns the next string from `plan.inputs` if any are left. Otherwise raises `StdinNotAvailableError("input() can't be used during grading; set the value in code")`. `sys.stdin` is `/dev/null`. |
| Network | Docker/k8s: none at the network level. bwrap: `--unshare-net`. rlimit mode: `socket.socket.connect`, `socket.create_connection` and `socket.getaddrinfo` are patched to raise `NetworkDisabledError` (best effort, documented in ADR-013). |
| `sys.exit` / `exit()` / `quit()` | Caught per cell (§6.7). `os._exit` kills the process → partial evaluation. |
| Matplotlib | `MPLBACKEND=Agg`. `plt.show()`, `plt.close()`, `Figure.savefig()` and `plt.clf()` are wrapped to **snapshot the figure first** (`figure_snapshot(fig)`), so closed or shown charts are still graded. |
| Output | Per-cell stdout+stderr capped at 64 KiB (then "…truncated"), with 1 MiB total. Section stdout is stored for `output` checks (capped at 256 KiB). `display()` appends `repr`/`text/plain` (via `_repr_pretty_`, `__repr__`, or pandas `to_string(max_rows=60)`) to the section output. |
| Progress bars / ANSI | ANSI escapes are stripped. Carriage-return progress lines keep only the final state. |
| Recursion | Default limit. `RecursionError` is a cell error. |
| Threads / subprocess | `subprocess` and `os.system` are allowed (in docker/bwrap they can't reach anything outside). In rlimit mode they are blocked by `RLIMIT_NPROC` headroom of 16 plus a patched `subprocess.Popen` that raises `SubprocessDisabledError`. Leftover threads are ignored at exit (`os._exit`). |
| `__file__`, `sys.argv` | `__file__` is undefined, as in Jupyter. `sys.argv = ["ipykernel_launcher.py"]`, so `argparse` behaves as it does in Jupyter (`parse_args()` fails; use `parse_args([])`). |
| Warnings | Shown in cell stderr. `DeprecationWarning`/`FutureWarning` are filtered to once per location. |
| Time | `time.sleep` is allowed and counts toward the timeout. The clock is not frozen. |

### 6.10 Exports (student process → judge)

| Value type | Format | Notes |
|---|---|---|
| `None`, `bool`, `int`, `float`, `str`, `complex`, `Decimal`, `Fraction`, numpy scalar | JSON with type tags: `{"t":"float","v":"nan"}` etc. | `int` > 2⁶³ → `{"t":"int","v":"<decimal string>"}`. Strings > 1 MiB → `too_large`. |
| `list`, `tuple`, `set`, `frozenset`, `dict`, `range` | Tagged JSON, recursive | Depth ≤ 20 and ≤ 100,000 leaves, else `too_large`. Dict keys exported as tagged values (list of pairs). |
| `numpy.ndarray` | `.npy` (`np.save`, `allow_pickle=False`) | Object-dtype arrays → converted to a tagged JSON list if ≤ 100k items, else `unsupported`. |
| `pandas.Series`, `DataFrame`, `Index`, `Categorical` | Arrow IPC file, with pandas metadata (`pa.Table.from_pandas(preserve_index=True)`) | Fallbacks in order: (1) cast object columns to string with note `object_cast`; (2) `MultiIndex` columns → flatten with `" / "` join, note; (3) duplicate column names → `to_json(orient="split")` with note. More than 25 MiB → `too_large`. |
| `datetime`, `date`, `time`, `timedelta`, `Timestamp`, `Timedelta`, `Period` | Tagged JSON, ISO strings + tz | |
| Function / class / module / generator / file / model object | Not exported: `unsupported` with its type name | `function` checks call it inside the student process instead (§7.4). |
| Matplotlib figure | Figure summary JSON (§7.6) | |

Every export also carries `type` (qualified name) for messages ("got `list`, expected `DataFrame`").

### 6.11 Result line (judge → sandbox stdout)

```json
{
  "runner_version": "2.0.0",
  "status": "ok | invalid_notebook | unsupported_format | wrong_language | too_large | runner_error",
  "duration_s": 7.42,
  "cells": [{"index": 3, "section": "q1", "status": "ok", "seconds": 0.21}, {"index": 9, "section": "q3", "status": "error", "ename": "KeyError", "evalue": "'Size'", "tb": "...", "note": null}],
  "sections": {"q1": {"found_by": "markdown", "cells": [2, 3]}, "q7": {"found_by": "missing"}},
  "checks": [{"id": "q3-value-1", "outcome": "error", "message": "Q3's code raised KeyError: 'Size' (cell 9)", "diff": null, "seconds": 0.0}],
  "notes": [{"code": "path_mapped", "detail": "C:\\Users\\asha\\tips.csv → tips/v1/tips.csv"}],
  "process": {"exit": "done | died | killed_total_timeout | killed_memory", "peak_rss_mb": 212}
}
```

The **judge reports outcomes only.** Points are computed by the backend (§9), so scoring changes don't need an image rebuild.

### 6.12 Modes

| Mode | Input | Output |
|---|---|---|
| `grade` | submission, spec, reference bundle | Result line (above). |
| `reference` | solution, spec (no reference) | Result line plus `reference.zip` written to `<staging>/reference_out/` (exports, figure summaries, function outputs for all example and hidden cases, last expressions, section stdout, starter hashes are added by the backend). |
| `probe` | a notebook (solution or starter) | Result line plus `probe.json`: per section, every top-level name with type, size and a value fingerprint (SHA-256 of the export bytes); functions defined (name, signature, `inspect.getsource` first line); literal call examples found by AST; figures; last expression; stdout digest; markdown cell texts. Used by Generate (§11). |

---

## 7. Check kinds: exact semantics

Every check has these fields:
- `id` (unique in the spec, `^[a-z0-9][a-z0-9_-]{0,59}$`);
- `kind`;
- `points` (> 0, ≤ 1000);
- `at` (section id or `"end"`, default: the criterion's section or `"end"`);
- `visibility` (`sample` | `hidden`, default `hidden`);
- `description` (optional, generated if empty).

Possible outcomes:

| Outcome | Meaning | Counts as |
|---|---|---|
| `passed` | The condition holds. | Points earned. |
| `failed` | It ran and the answer is wrong. | 0 points. |
| `missing` | The name, function or figure doesn't exist at `at`. | 0 points. |
| `error` | The section's cells raised before the value existed, or the function call raised. | 0 points. |
| `timeout` | A cell or call hit its limit. | 0 points. |
| `not_run` | The process died, the total budget ran out, or the notebook-level status isn't `ok`. | 0 points. |
| `unsupported` | The value can't be compared automatically. | 0 points, plus a staff warning. |

`skipped` is used only for manual hints and is never scored.

### 7.1 `value`

| Field | Type | Default |
|---|---|---|
| `name` | Python identifier or dotted attribute (`model.coef_`, max 3 levels; attributes read via `getattr` in the student process) | required |
| `compare` | options from §8 | type-dependent defaults |
| `expected` | `"reference"` or a literal (tagged JSON) | `"reference"` |

- **Pass:** the student export at `at` equals the expected value under §8.
- **Missing:** "`big_dinners` isn't defined at the end of Q3".
  - If a later section defines it, add the hint "it's created later, in Q5".
- **Error:** the name is missing **and** a cell in that section raised → "Q3's code raised KeyError: 'Size' (cell 9), so `big_dinners` was never created".
- **Unsupported:** "`model` is a `RandomForestClassifier`; it can't be compared automatically".
  - This must be caught at Verify (§12), so it can only happen if a student assigns an unexpected type, which then counts as `failed` with "expected `DataFrame`, got `RandomForestClassifier`".

### 7.2 `section_value`

The same as `value`, but compares the section's captured `last_expr`.

- If there is no trailing expression: `missing` → "Q5 should end with an expression that shows the result (e.g. `result` on the last line)".
- **Fallback:** when `last_expr` is missing but the section printed or displayed exactly one value whose `repr` equals the reference's `repr` → `passed`, with the note "matched by displayed output".

### 7.3 `output`

| Field | Values |
|---|---|
| `mode` | `exact` \| `contains` \| `regex` \| `numbers` |
| `expected` | string (exact/contains), pattern (regex), or `"reference"` (uses the solution's section stdout) |
| `normalize` | `strip_trailing_ws` (default true), `collapse_blank_lines` (true), `casefold` (false) |
| `rtol` / `atol` | for `numbers` mode (defaults 1e-6 / 1e-9) |

- **Source:** the section's captured stdout + `display` text.
- **`numbers` mode:**
  - extracts all numbers with `[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?` (thousands separators removed first: `\d{1,3}(,\d{3})+`);
  - compares the sequences elementwise with tolerances;
  - the length must match unless `allow_extra: true`.
- **Regex:** `re.search` with a 1 s timeout (compiled in the judge, never in the student process). Spec validation rejects patterns over 500 chars.

### 7.4 `function`

| Field | Type | Default |
|---|---|---|
| `name` | function name (or `Class.method`, which calls the method on a fresh instance with `init_args`) | required |
| `cases` | `[{id, args: [tagged], kwargs: {}}]`, the visible examples | from the solution's literal calls (§11) |
| `hidden` | `{count: 1..50, generators: [...per-arg spec]}` | none |
| `compare` | §8 options applied to the return value | |
| `call_timeout_s` | | 2 |
| `check_mutation` | require arguments unchanged after the call | false |
| `scoring` | `all` (every case must pass) \| `proportional` (points × passed/total) | `all` |

**Arg generators** (deterministic: seeded with `spec_version` + `check.id`):

| Generator | Produces |
|---|---|
| `int(lo,hi)` | an int in the range |
| `float(lo,hi,decimals?)` | a float in the range |
| `choice([...])` | one of the listed values |
| `str(alphabet,minlen,maxlen)` | a string |
| `list(gen,minlen,maxlen)` | a list of generated items |
| `frame(columns:{name:gen}, rows:lo..hi)` | a DataFrame, sent as Arrow |
| `perturb(example_index, rel=0.2)` | a variation of an existing example |

- **Hidden cases are generated in the backend when the spec is verified,** and stored only in the reference bundle (never in `spec.json` that reaches the student process). The judge sends case *inputs* to the student process **after** the notebook has executed. Reference *outputs* never leave the judge.
- **Each call** receives deep copies of the arguments (`copy.deepcopy`), runs under its own `Deadline(call_timeout_s)`, and has its return value exported like a value.
- A function that **prints instead of returning** gets the message "returned None; did you `print` instead of `return`?" when stdout during the call was non-empty and the reference return value is not None.
- **Generators/iterators returned:** if the reference returns a list and the student returns a generator, the student process materialises up to 10,000 items, with note `materialised_iterator`.

### 7.5 `code` (static analysis)

The AST is analysed in the **judge** on the transformed source of the section's cells (or all cells). It never executes anything.

| Rule | Meaning |
|---|---|
| `must_call: [names]` | Some call's function name or attribute name matches (`groupby` matches `df.groupby(...)`, `pd.DataFrame.groupby`). |
| `must_not_call: [names]` | No such call. |
| `must_import: [modules]` / `must_not_import: [modules]` | Checks `import x`, `from x import y`, `__import__("x")` (literal), and `importlib.import_module("x")` (literal). |
| `no_loops: true` | No `for`/`while` statements (comprehensions are allowed unless `no_comprehensions`). |
| `no_literal_answer: {name, rtol}` | No numeric literal in the section is within `rtol` (default 1e-4) of the reference value of `name`. Only literals whose absolute value is not in {0, 1, 2, 10, 100} and that have ≥ 3 significant digits count. This catches `avg_tip_pct = 16.08`. |
| `max_lines: n` | Counts non-blank, non-comment lines. |

An AST parse failure (a syntax error left after transform) gives `error` with the syntax message.

### 7.6 `figure`

The figure summary is produced in the student process for each figure that exists at section end or was snapshotted by the wrapped `show`/`close`/`savefig`:

```json
{"axes": [{"title": "Average tip by day", "xlabel": "day", "ylabel": "tip ($)",
           "legend": ["tip"], "kind": "bar", "series": 1,
           "bars": {"labels": ["Fri","Sat","Sun","Thur"], "heights": [2.73,2.99,3.26,2.77], "orientation": "v"},
           "lines": [], "scatter": [], "hist": null, "pie": null, "images": 0,
           "xticklabels": ["Fri","Sat","Sun","Thur"]}], "suptitle": ""}
```

**Kind inference per axes:**
1. `PathCollection` with > 1 offsets → `scatter`.
2. `BarContainer`s: contiguous, equal-width bars from `hist` (patches created by `Axes.hist`, detected through `ax.containers` with `datavalues` and touching edges) → `hist`; otherwise `bar`/`barh` by orientation.
3. `Wedge` patches → `pie`.
4. Box-plot whiskers and caps (lines tagged by `Axes.boxplot` return values; detect the `boxplot` artist set) → `box`.
5. `Line2D` with ≥ 2 points that are not error bars → `line`.
6. `AxesImage` → `image`.

An axes can match several kinds. Seaborn's error-bar lines don't turn a bar chart into a line chart, because bars take precedence when both exist and the line count equals the bar count (error-bar heuristic).

| Field | Meaning |
|---|---|
| `type` | Expected kind, or `any`. |
| `series` | Number of bar containers, lines or scatter collections. |
| `title`, `xlabel`, `ylabel`, `legend` | `true` (non-empty) or a regex. |
| `data` | `{match: true, rtol: 0.02}`: bars compared by label → height mapping (order-insensitive); lines by y-data after sorting by x; scatter by sorted point sets (≤ 5,000 points, otherwise compares summary statistics). |
| `axes_index` | Which axes. Default: any axes that satisfies every field. |
| `count` | Number of figures in the section. |

- No figure at all → `missing`: "No chart was drawn in Q6".
- A plotly/altair/bokeh object displayed in the section → `unsupported` with note `non_matplotlib_chart`. The teacher can grade it manually.

### 7.7 `runs`

| Field | Default |
|---|---|
| `scope` | `all` or a section id |
| `max_errors` | 0 |
| `min_ok_fraction` | — |

It passes when the scope's cell errors (`error`, `timeout`, `syntax_error`) are ≤ `max_errors`, or the ok-fraction is ≥ `min_ok_fraction` when that is set.

### 7.8 `answered`

Text: all markdown cells in the section, plus string literals assigned to `answer_*` names.
- Placeholder lines are removed: lines equal to the starter's markdown for that section, and common placeholders ("Your answer here", "TODO", "Write your answer", "…").
- It passes when the remaining word count is ≥ `min_words` (default 15).

It is normally used as a **hint** on a manual criterion. It is shown to the teacher and not scored unless `scored: true`.

### 7.9 Manual criteria

A criterion with `manual: true` has no scored checks. It may list `hints` (`answered`, `runs`, `output` with `scored: false`). The draft grade leaves it empty (§15.2).

### 7.10 `assert` (advanced)

Fields:
- `code`: Python run after the notebook in the **student process**, against a **shallow copy** of the namespace exposed as `ns` (also injected as globals). Helper functions are available: `close(a, b, rtol)` and `frame_equal(a, b, **opts)`.
- `timeout_s`: default 5.

**Trust note:** asserts run next to student code, so a determined student could forge their result.
- The UI labels these checks "Advanced (runs with student code)".
- Generated specs never use them.
- The Verify report warns when more than 50% of the points depend on asserts.
- Imported practice-exercise tests become asserts (§11.6).

---

## 8. Value comparison rules

The judge loads a student export and a reference export, then applies these rules. Defaults can be overridden in `compare`.

| Expected type | Rule | Options (default) |
|---|---|---|
| `int` | Numeric equal to an `int`, `float`, numpy number or `Decimal`. `bool` never equals `int` (prevents `True == 1`). | `strict_type` (false) |
| `float` | `math.isclose(a, b, rel_tol=rtol, abs_tol=atol)`. NaN equals NaN when `nan_equal`. ±inf only equals the same inf. | `rtol` (1e-6), `atol` (1e-9), `nan_equal` (true) |
| `bool` | Equals a `bool` or numpy bool only. | |
| `str` | Exact. | `strip` (false), `casefold` (false), `normalize_ws` (false) |
| `None` | Only `None`. | |
| `list` / `tuple` | Same length, elementwise recursive. `tuple` ≙ `list` unless `strict_type`. | `ignore_order` (false): multiset compare by canonical sort key (type name, value); unsortable → O(n²) matching up to 2,000 items |
| `set` / `frozenset` | Same elements (numeric tolerance not applied; exact). | |
| `dict` | Same key set (keys compared exactly, `1` ≙ `1.0` unless `strict_type`), values recursive. | `ignore_extra_keys` (false) |
| `ndarray` | Same shape. `np.allclose(equal_nan=True)` for numeric kinds, exact for others. dtype kinds compatible (int ≙ float) unless `check_dtype`. | `check_dtype` (false), `rtol`, `atol` |
| `Series` | `pd.testing.assert_series_equal(check_dtype=False, check_names=False, check_exact=False, rtol, atol, check_categorical=False, check_index_type=False)`. | `ignore_index` (false) → `reset_index(drop=True)` both; `ignore_order` (false) → sort by index then values; `check_name` (false) |
| `DataFrame` | `pd.testing.assert_frame_equal(check_dtype=False, check_like=True, check_exact=False, rtol, atol, check_index_type=False, check_column_type=False, check_categorical=False, check_freq=False)`. | `ignore_index` (false); `ignore_row_order` (false) → sort by all columns (mixed types → sort by `astype(str)`); `columns` (subset to compare); `check_column_order` (false); `shape_only` (false); `check_column_names` (true) |
| `Index` | As `Series` of its values. | |
| `datetime`-like | Equal instants. tz-aware vs naive → `failed` with "timezone mismatch". | |
| Categorical | Compared as values (categories ignored unless `check_categories`). | |
| `pd.NA` / `NaT` | Treated as missing; equal to each other when `nan_equal`. | |
| `complex` | Real and imaginary parts compared separately with the float rule. | |
| Other | `unsupported`. | |

**Type mismatch** (for example a list where a Series is expected):
- if `coerce: true` (default **true** for Series ← list/ndarray and DataFrame ← dict of lists), convert and compare, with note `coerced`;
- otherwise `failed` with "expected `DataFrame`, got `list`".

**Diffs** are stored in the check result, max 8 KiB:

| Type | Diff |
|---|---|
| Scalar | `{expected, got}`. `expected` is omitted for hidden checks in student views. |
| Sequence | First differing index plus up to 5 items of context. |
| DataFrame | `{shape: [exp, got], missing_columns, extra_columns, dtype_notes, rows: [{index, column, expected, got}]}` (first 10 differing cells), plus `head` of both (5 rows, 8 columns, values truncated to 40 chars). |
| Figure | Per-field mismatch list ("ylabel missing", "expected bar, got line"). |

---

## 9. Scoring algorithm

`score_run(results, spec, rubric) → (criteria_points, auto_score, auto_max)`:

```python
D2 = Decimal("0.01")
def round2(x: Decimal) -> Decimal: return x.quantize(D2, rounding=ROUND_HALF_UP)

criteria_points = {}
for criterion in rubric.criteria (by position):
    sc = spec.criteria.get(criterion.key)
    if sc is None or sc.manual:
        criteria_points[criterion.id] = None                    # manual / not covered
        continue
    scored = [c for c in sc.checks if c.scored]                  # hints excluded
    total_w = sum(Decimal(c.points) for c in scored)             # validated > 0
    earned_w = sum(Decimal(c.points) * fraction(results[c.id]) for c in scored)
    # fraction(): 1 for passed, 0 for every other outcome, cases_passed/total for
    #             proportional function checks
    frac = earned_w / total_w
    if sc.all_or_nothing: frac = Decimal(1) if earned_w == total_w else Decimal(0)
    pts = round2(frac * Decimal(criterion.max_points))
    criteria_points[criterion.id] = min(pts, Decimal(criterion.max_points))

auto_ids = [cid for cid, p in criteria_points.items() if p is not None]
auto_score = round2(sum(criteria_points[cid] for cid in auto_ids))
auto_max   = round2(sum(Decimal(rubric[cid].max_points) for cid in auto_ids))
```

Rules and edge cases:
1. **Notebook-level failures.** If the run `status != "ok"` (wrong language, too large, invalid), every auto criterion gets 0. The run is still `done` (it's the student's notebook, not a platform failure).
2. **Platform failures** (the sandbox didn't produce a result, or the judge crashed: `runner_error`) never produce points. The run becomes `error` (§14.3).
3. **Rounding.** Per criterion half-up to 2 dp; the total is the sum of the rounded criterion points. This matches the rubric form's 2-dp display.
4. **Spec vs rubric drift.**
   - A spec criterion key missing from the rubric makes the spec **stale**: the run is cancelled with `spec_stale`, and the UI asks for re-verification.
   - A rubric criterion without a spec entry counts as manual.
   - Rubric `max_points` changes need no re-verify, because scaling happens at scoring time.
5. **`auto_score` stored on the Submission** is the raw auto total. The late penalty is not included (§15.5). `auto_max_score` (new column) is stored next to it, so lists can show "10 / 12".
6. **Determinism.** Scoring is pure Python on stored results. `POST …/rescore` (staff) recomputes points from stored results after a rubric `max_points` change, without re-running anything.

---

## 10. The grading spec (schema and validation)

### 10.1 Stored spec (`autograde_specs.spec`, Pydantic `AutogradeSpec`)

```yaml
schema: 1
runtime:
  cell_timeout_s: 20          # 1..120
  total_timeout_s: 120        # 10..900, must be ≥ cell_timeout_s
  memory_mb: 384              # 128..2048, clamped to settings.autograde_max_memory_mb
  seed: 0
  inputs: []                  # strings returned by input(), in order
datasets: ["tips/v1"]         # slug/vN; validated against the catalogue
sections:
  mode: auto                  # auto | none | custom
  custom: []                  # [{id: q1, heading_regex: "...", tag: "..."}] when mode=custom
criteria:
  q1:                         # MUST equal a rubric criterion key
    section: q1               # default `at` for its checks
    manual: false
    all_or_nothing: false
    checks:
      - {id: q1-shape, kind: value, name: tips, points: 1, compare: {shape_only: true}, visibility: sample}
      - {id: q1-frame, kind: value, name: tips, points: 1}
  q7:
    section: q7
    manual: true
    hints: [{id: q7-answered, kind: answered, min_words: 20}]
visibility:
  show_messages: after_release   # never | after_release | always (always = also in Check my work)
  show_expected_for_sample: true
starter_hashes: [...]            # filled by backend at verify (normalised code-cell hashes)
```

### 10.2 Validation (`AutogradeSpec.model_validate` plus `validate_against(rubric, catalogue)`)

| Rule | Error code |
|---|---|
| Check ids are unique across the spec. | `SPEC_DUPLICATE_CHECK_ID` |
| Each criterion key exists in the rubric (enforced at save; at run time it makes the spec stale instead). | `SPEC_UNKNOWN_CRITERION` |
| A non-manual criterion has ≥ 1 scored check, and the sum of points is > 0. | `SPEC_EMPTY_CRITERION` |
| ≤ 200 checks, ≤ 50 criteria, ≤ 50 hidden cases per function, ≤ 20 datasets. | `SPEC_TOO_LARGE` |
| `name` is an identifier or a dotted path (≤ 3 parts) with no dunder parts. | `SPEC_BAD_NAME` |
| Regexes compile and are ≤ 500 chars. | `SPEC_BAD_REGEX` |
| Datasets exist and the version is published. | `SPEC_UNKNOWN_DATASET` |
| `auto_release` mode requires every rubric criterion to be non-manual and covered (checked on the mode change and on spec save). | `AUTO_RELEASE_NEEDS_FULL_COVERAGE` |
| `assert` code compiles (`compile(code, "<assert>", "exec")`) and is ≤ 20 KiB. | `SPEC_BAD_ASSERT` |

### 10.3 Versioning

- `PUT …/autograder` always inserts a new row with `version = max + 1` and `status = "draft"`.
- `verify` marks that row `verified` and sets `assignments.autograde_spec_id` to it, which makes it **active**.
- Older verified rows stay for the audit trail. A new draft does not deactivate the current active spec until it is verified.
- **The spec becomes stale** (active, but runs refuse it with `spec_stale`) when:
  - a rubric criterion key that it references is deleted;
  - a dataset version it uses is unpublished;
  - the solution notebook version is replaced. Replacing the solution creates a new draft and leaves the active spec as it is.

### 10.4 Compiled runner spec (`spec.json` sent to the sandbox)

The backend compiles the stored spec into what the runner needs:
- sections config, runtime, datasets (with absolute file paths and the basename index);
- export requests: `{name, at}` deduplicated across checks;
- `capture_last_expr` sections, figure sections;
- function checks *without* hidden cases (cases go in the reference bundle);
- assert checks, code rules, starter hashes, and markdown placeholders per section.

**Compiled fields never include points or visibility.**

---

## 11. Generate checks from a solution

### 11.1 Probe

The worker runs `probe` mode on the **solution** and on the **starter** (two sandbox runs), using the same datasets and runtime as the draft (defaults: the datasets referenced by literal paths in the solution, a 30 s cell timeout and a 300 s total).
- **Starter missing** (an assignment without a starter): every solution name counts as "new".
- **Probe of the solution fails** (any cell error): Generate stops with `GENERATE_SOLUTION_FAILED` and lists the failing cells. A solution must run cleanly.

### 11.2 Sections

1. Use the solution's sections (§6.6).
2. If the solution has **no markers**, align solution and starter code cells with `difflib.SequenceMatcher` on normalised sources.
   - Each maximal run of changed or inserted solution cells becomes a synthetic section `task1…n`.
   - The generator then proposes **inserting markers into the starter** ("Add `# Task 1` comments to your starter so students' answers can be located") as an optional step, applied only if the teacher clicks it (it creates a new starter version).
3. Sections that differ in nothing (identical code, no new names) produce no criterion.

### 11.3 Candidate answers per section

For each section `s`:
1. **New or changed names** are those whose solution fingerprint at the end of `s` differs from the starter's at the end of `s` (or which don't exist in the starter). Exclude:
   - names starting with `_`;
   - modules, and classes or functions imported from modules (`__module__` not `__main__`);
   - IPython leftovers (`In`, `Out`, `get_ipython`, `exit`, `quit`);
   - names only ever bound as loop targets, comprehension variables or `with … as`, found by AST;
   - values that can't be exported (they go into the report: "`model` can't be compared automatically; add an Advanced check if needed");
   - values > 25 MiB.
2. **Ranking:**
   - names mentioned in backticks in the section's markdown ("store the result in `avg_tip_pct`") are ranked first and pre-selected;
   - names assigned in the last code cell of the section are pre-selected;
   - everything else is proposed but **unselected**.
3. **Functions** defined in `s` and not in the starter (or changed bodies, compared by hash of `inspect.getsource`) become `function` checks:
   - `cases` come from literal calls in the solution (AST `Call` nodes with literal args, up to 5);
   - `hidden` comes from argument types inferred from those cases (int → `int(min*0.5, max*1.5)`, float → `float(...)`, str → `choice(seen)`, DataFrame → `frame(...)` from the dataset columns used);
   - with no example calls, the check is proposed with an "add example inputs" warning and is unselected.
4. **Figures** drawn in `s` become one `figure` check:
   - `type` and `series` come from the summary;
   - `title`, `xlabel`, `ylabel` and `legend` are set to `true` only where the solution has them;
   - `data.match` is true with `rtol` 0.02.
5. **Last expression** (with no assignment) → `section_value`.
6. **Stdout only** (no names, no figures, no last expression, but prints) → `output` with `mode: numbers` if digits are present, else `contains` on the last non-empty line.
7. **Markdown answers:** a solution markdown cell in `s` whose text differs from the starter's and is ≥ 10 words → `manual: true` criterion with an `answered` hint.

### 11.4 Compare-option inference

| Solution value | Proposed compare options |
|---|---|
| DataFrame from boolean filtering (index not a RangeIndex 0..n-1) | `ignore_index: true` |
| DataFrame with rows that are sorted in the solution | `ignore_row_order: false`. Otherwise `true` if the section's code has no `sort_values`/`sort_index`/`nlargest`/`nsmallest`. |
| Float | `rtol: 1e-6` |
| Rounded float (≤ 2 decimals in the repr) | `atol: 0.005` |
| Strings | exact |

### 11.5 Points and rubric proposal

1. Each selected check gets 1 point.
2. Each section becomes one criterion: key `q1` (or `task1`), label from the heading text (≤ 200 chars; "Q1 · Load the data"), and `max_points` equal to the number of checks.
3. **If the assignment already has a rubric** with the matching keys, map checks to those criteria and keep the teacher's `max_points`. Unmatched sections are listed in `rubric_proposal.unmatched`.
4. **If the rubric has the default single "Overall" criterion** (created by `_initial_criteria`) and is unlocked, the proposal replaces it.
5. The rubric is only changed when the teacher clicks **Apply rubric**, through the existing `upsert_rubric` path, so all its rules (lock, totals) apply.

### 11.6 Import from the linked practice exercise / copy from another assignment

- **Import:** every `exercise.evaluation.tests[i]` becomes `{kind: assert, id: f"ex-{test.id}", code: test.code, points: 1, visibility: sample if test.sample else hidden}`. They go under one criterion: the first rubric criterion, or a new one, `exercise`.
- **Copy:** clone the other assignment's latest verified spec as a new draft.
  - Criterion keys are remapped by key, then by position. Unmappable criteria are dropped, with a report.
  - The datasets carry over. A Verify run is required before activation.

---

## 12. Verify gate

`autograde_verify` job steps (stored as `verify_report`):

| # | Step | Hard / soft | Failure message |
|---|---|---|---|
| 1 | Validate the spec against the rubric and catalogue (§10.2). | hard | The specific validation error. |
| 2 | Run `reference` mode on the solution → reference bundle. Every requested name exists and is exportable; every function case returns without error or timeout. | hard | "`big_dinners` isn't created by the solution", "tip_pct raised ZeroDivisionError for hidden case 7 (bill=0.0)" → suggest changing the generator range. |
| 3 | Run `reference` again and compare bundle fingerprints → deterministic. | hard | "Q2 differs between two runs of your solution (random numbers? current time?). Use a seed or a tolerance." |
| 4 | Grade the **solution** as a submission → 100% of auto points. | hard | Lists the failing checks: usually compare options (e.g. an index difference introduced by `ignore_index`). |
| 5 | Grade the **starter** as a submission → ≤ 10% of auto points (`settings.autograde_starter_max_fraction`). | hard, can be overridden | "These checks pass on the untouched starter: q1-shape". Overridable with `acknowledge_starter: true`, for sheets that intentionally pre-fill. |
| 6 | Timing: the solution's grading duration ≤ 50% of `total_timeout_s`. | soft (warning) | "Your solution takes 70 s of the 120 s limit; slower student code may time out". |
| 7 | Libraries: every module the solution imports is importable in the sandbox. | hard | "`xgboost` isn't installed in the course environment". |
| 8 | Assert share ≤ 50% of the points. | soft | Trust warning (§7.10). |
| 9 | Hidden cases: ≥ 1 hidden case for each function check whose visible cases are all present in the starter's markdown (students can see them). | soft | "All `tip_pct` cases are visible to students; add hidden cases to catch hard-coding". |

When it passes:
1. Store the reference bundle in `autograde_blobs`, keyed by SHA-256, and set `spec.reference_sha256`.
2. Store `starter_hashes`.
3. Set `status = verified` and make the spec active.
4. Return the report.

---

## 13. Data model and migration

### 13.1 New tables (migration `c1d2e3f4a5b6_autograder`, `down_revision = "b9c0d1e2f3a4"`)

```python
class AutogradeSpec(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "autograde_specs"
    __table_args__ = (UniqueConstraint("assignment_id", "version", name="uq_autograde_spec_version"),)
    assignment_id   = FK assignments.id ondelete=CASCADE, index
    version         = Integer, not null
    status          = String(16) not null default "draft"        # draft | verified
    spec            = JSON not null
    solution_version_id = FK notebook_versions.id ondelete=SET NULL, nullable
    reference_sha256 = String(64) nullable                         # → autograde_blobs
    verify_report   = JSON nullable
    rubric_proposal = JSON nullable                                # from Generate
    created_by      = FK users.id not null
    created_at      = DateTime(tz) not null default utcnow
    verified_at     = DateTime(tz) nullable

class AutogradeRun(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "autograde_runs"
    __table_args__ = (
        Index("ix_autograde_runs_submission_created", "submission_id", "created_at"),
        Index("ix_autograde_runs_assignment_status", "assignment_id", "status"),
        Index("ix_autograde_runs_user_trigger", "user_id", "trigger", "created_at"),
        CheckConstraint("(trigger = 'try') = (submission_id IS NULL)", name="ck_autograde_try_has_no_submission"),
    )
    assignment_id   = FK assignments.id ondelete=CASCADE, not null
    submission_id   = FK submissions.id ondelete=CASCADE, nullable
    user_id         = FK users.id ondelete=CASCADE, not null       # the student
    notebook_version_id = FK notebook_versions.id, not null
    spec_id         = FK autograde_specs.id ondelete=SET NULL, nullable  # set when started
    status          = String(16) not null default "queued"         # queued|running|done|error|cancelled
    trigger         = String(16) not null                          # submit|rerun|bulk|manual|try|seed
    cancel_reason   = String(40) nullable                          # superseded|spec_missing|spec_stale|assignment_deleted|disabled
    attempt         = Integer not null default 0
    requested_by    = FK users.id nullable                         # staff for rerun/manual
    queued_at, started_at, finished_at = DateTime(tz)
    heartbeat_at    = DateTime(tz) nullable
    duration_s      = Float nullable
    runner_version  = String(20) nullable
    sandbox         = String(16) nullable                          # docker|kubernetes|bwrap|rlimit|local
    notebook_status = String(24) nullable                          # ok|wrong_language|too_large|invalid_notebook|unsupported_format
    score           = Float nullable
    max_score       = Float nullable
    criteria        = JSON nullable                                # {criterion_id: points|null}
    results         = JSON nullable                                # checks[] as returned + points
    cells           = JSON nullable
    notes           = JSON nullable
    error           = Text nullable                                # platform error (status=error)
    grade_id        = FK submission_grades.id ondelete=SET NULL, nullable  # draft/released revision created from it

class AutogradeBlob(Base):
    __tablename__ = "autograde_blobs"
    sha256     = String(64) primary key
    size_bytes = Integer not null
    content    = LargeBinary not null                              # ≤ settings.autograde_reference_max_bytes (20 MiB)
    created_at = DateTime(tz) not null default utcnow
```

### 13.2 Changes to existing tables (all additive)

| Table | Column | Type | Default | Purpose |
|---|---|---|---|---|
| `assignments` | `autograde_mode` | String(16) not null | `"off"` | off \| review \| auto_release |
| `assignments` | `autograde_spec_id` | FK autograde_specs.id, nullable, `use_alter=True` (circular FK) | NULL | Active verified spec. |
| `submissions` | `auto_max_score` | Float nullable | NULL | Denominator for `auto_score`. |
| `submissions` | `autograde_status` | String(16) nullable | NULL | Denormalised latest run status for fast lists. |
| `submission_grades` | `source` | String(16) not null | `"manual"` | manual \| auto \| auto+manual |
| `submission_grades` | `autograde_run_id` | FK autograde_runs.id ondelete=SET NULL, nullable | NULL | Evidence link. |
| `jobs` | `priority` | Integer not null | 100 | Lower runs first. |
| `jobs` | `heartbeat_at` | DateTime(tz) nullable | NULL | Long-job lease (§14.4). |

New index on jobs: `ix_jobs_claim (status, priority, run_at)`.

**Data migration:** insert the system user `autograder@opencs.local` (`role="system"`, `display_name="Autograder"`, `hub_username="autograder-system"`, `is_active=False`, `password_hash=None`) if it is absent. Downgrade deletes it only if it has no grades.

**Downgrade:** drop the new columns, the index and the tables, in reverse order. Grades with `source != "manual"` stay, as ordinary revisions.

### 13.3 Model touch points

- Exclude `role == "system"` users from:
  - admin user lists;
  - people pickers;
  - analytics "students" queries (grep `User.role` and `Enrollment`; the system user is never enrolled, so most queries are already safe).
- `Assignment` relationships: `autograde_specs` (`cascade="all, delete-orphan"`, foreign key on `assignment_id`, **not** the circular one).

---

## 14. Backend services, jobs and state machines

### 14.1 New module `backend/app/autograde/`

```
models.py      AutogradeSpec, AutogradeRun, AutogradeBlob
schemas.py     AutogradeSpecIn/Out, CheckIn (discriminated union by kind), RunOut, RunSummary, VerifyReport, GenerateResult, TryRequest
spec.py        validation, compile_for_runner(), stale detection
scoring.py     score_run() (§9) — pure functions, heavily unit-tested
sandbox.py     run_autograde(staging, mode) → (stdout, stderr, rc); reuses integrations.grader strategies; adds BwrapSandbox, RlimitSandbox
staging.py     build staging dir (spec.json, reference.zip, submission.ipynb, dataset symlink index)
reference.py   build/load reference bundles (AutogradeBlob)
generate.py    probe → proposals (§11)
verify.py      gate (§12)
service.py     AutogradeService (public API used by routers, GradingService and jobs)
policy.py      apply_grade_policy() (§15.2)
router.py      endpoints (§16)
worker.py      GradingWorkerPool + job handlers
```

`AutogradeService` (signatures):

```python
class AutogradeService:
    def __init__(self, db: Session, sandbox: AutogradeSandbox | None = None): ...
    # spec
    def get_spec(self, user, assignment_id) -> dict                       # active + latest draft
    def save_spec(self, user, assignment_id, payload: AutogradeSpecIn) -> dict
    def attach_solution(self, user, assignment_id, *, upload=None, notebook_id=None) -> dict
    def request_generate(self, user, assignment_id) -> TaskOut
    def request_verify(self, user, assignment_id, *, spec_version: int, acknowledge_starter=False) -> TaskOut
    def copy_from(self, user, assignment_id, other_assignment_id) -> dict
    def import_exercise(self, user, assignment_id) -> dict
    def set_mode(self, user, assignment_id, mode) -> dict                 # used by PATCH /assignments
    # runs
    def on_submission(self, submission: Submission) -> AutogradeRun | None   # called inside GradingService txn, no commit
    def rerun(self, user, assignment_id, *, scope: Literal["latest","all_attempts","errors","stale"]) -> int
    def rerun_one(self, user, submission_id) -> RunOut
    def try_run(self, user, assignment_id, *, notebook_id=None, upload=None) -> RunOut
    def latest_for_submission(self, user, submission_id) -> RunOut | None   # visibility-filtered (§16.3)
    def get_run(self, user, run_id) -> RunOut
    def stats(self, user, assignment_id) -> dict
    def rescore(self, user, assignment_id) -> int
    # worker
    def execute_run(self, run_id: uuid.UUID, heartbeat: Callable[[], None]) -> None
    def execute_generate(self, task_payload) -> None
    def execute_verify(self, task_payload) -> None
```

`TaskOut` reuses the `jobs` table: `{task_id: job.id, status}`. `GET /autograder/tasks/{id}` reads the job status, plus the spec row's `rubric_proposal` or `verify_report`.

### 14.2 Run state machine

```
            on_submission / rerun / try / seed
                       │
                       ▼
   ┌──────────────► queued ───────────────┐
   │                   │ claim            │ superseded / spec missing / assignment deleted / autograde disabled
   │                   ▼                  ▼
   │  heartbeat lost  running ──────► cancelled
   │  (reclaim, attempt < 3)  │
   └──────────────────────────┤
                              ├── result ok ───────► done      (student-caused failures are still "done")
                              └── platform failure ─► error    (after 3 attempts, or non-retryable)
```

- **Transitions are guarded** with `UPDATE … WHERE status = <expected>` (optimistic). If 0 rows change, another worker won and this one does nothing.
- **Cancel** only from `queued`. A running run finishes, and its result is stored but flagged `superseded` if a newer attempt exists. Policy (§15.2) then does **not** create a draft for a superseded attempt.
- `done` and `error` are terminal. A re-run creates a **new** run row.

### 14.3 Failure classification

| Situation | Run status | Retry? | Shown as |
|---|---|---|---|
| Student code errors, timeouts, wrong answers, wrong language, too large | `done` | no | Score and per-check reasons. |
| Sandbox unavailable (docker daemon down, k8s API error, bwrap missing) | stays `queued`, job retried | yes (backoff 2, 4, 8 … up to 300 s, max `autograde_max_attempts`=3, then `error`) | "Waiting for the grader" → "Grader unavailable" (staff). |
| No result line, or unparsable result (`runner_error`) | `error` after 1 retry | 1 | "The grader crashed on this notebook; open it manually". If `process.exit == "died"` and the judge itself is gone: note `harness_killed` (possible tampering, §18.4). |
| Sandbox timeout (outer timeout = `total_timeout_s + 60`) | `done` if the judge printed a result (partial), else `error` | no | |
| Reference bundle missing and the rebuild fails | `error` | no | "Re-verify the autograder". |
| Spec stale | `cancelled` (`spec_stale`) | no | "Autograder needs re-verification". |
| DB error while storing | job fails, normal job retry | yes | |

### 14.4 Grading worker pool and leases

- **Settings:** `grading_worker_enabled` (default: equals `background_workers_enabled`) and `autograde_max_parallel` (default 1).
- **`GradingWorkerPool`** starts in the app lifespan (`main.py`, next to `job_worker_loop`) when enabled. It runs N daemon threads. Each thread loops:
  1. `claim(kinds=AUTOGRADE_KINDS)`, ordered by `priority`, then `run_at`, using `FOR UPDATE SKIP LOCKED`;
  2. run the handler;
  3. if nothing was claimed, sleep `autograde_poll_seconds` (2 s).
- **The existing `JobWorker._claim`** gains `exclude_kinds=AUTOGRADE_KINDS`, so it never takes grading jobs. Its stuck-job reclaim also skips those kinds.
- **Heartbeat.** While a run executes, a side thread updates `jobs.heartbeat_at` and `autograde_runs.heartbeat_at` every `autograde_heartbeat_seconds` (15 s), using its own DB session.
  - The grading reclaimer re-queues autograde jobs whose `heartbeat_at < now - 3 × heartbeat` (45 s) and whose status is `running`.
  - Reclaiming increments `attempt`. Each attempt's sandbox staging dir is unique, so a zombie run can't corrupt a new one, and storing results checks that `run.attempt` still matches (fencing token).
- **Priorities:**

  | Priority | Job kind |
  |---|---|
  | 5 | generate / verify (a teacher is waiting) |
  | 10 | submit |
  | 20 | try |
  | 50 | rerun / bulk |
  | 60 | seed |

- **Back-pressure.** `try` returns `429 AUTOGRADE_BUSY` when the queue holds more than `autograde_try_queue_limit` (30) pending jobs of priority ≤ 20.
- **Graceful shutdown.** On SIGTERM, threads stop claiming and wait up to 30 s for running sandboxes; then the process exits and leases expire. Nothing is lost, because the job is re-queued by the heartbeat timeout.

### 14.5 Job kinds

| Kind | Payload | Handler |
|---|---|---|
| `autograde_submission` | `{run_id}` | `execute_run` |
| `autograde_try` | `{run_id}` | `execute_run` (student-visible filtering at read time) |
| `autograde_generate` | `{assignment_id, spec_id, user_id}` | `execute_generate` |
| `autograde_verify` | `{assignment_id, spec_id, user_id, acknowledge_starter}` | `execute_verify` |
| `prune_autograde_try_runs` (maintenance, every 6 h) | `{}` | Delete try runs older than 7 days, and blobs no longer referenced by any spec. |

### 14.6 Concurrency rules (idempotency)

- **At most one `queued` or `running` run per (submission, trigger ∈ {submit, rerun, manual, bulk}).** A rerun request while one is pending returns the existing run (`409 RUN_IN_PROGRESS` for the single endpoint; skipped and counted for bulk).
- **Generate and verify:** one pending task per assignment, otherwise `409 TASK_IN_PROGRESS`.
- **Spec save during verify:** verify works on a specific `spec_id`. If a newer draft was saved meanwhile, the verified spec still becomes active (it was the one verified). The UI shows "a newer draft exists".

---

## 15. Interaction with existing grading

### 15.1 Changes to `GradingService`

| Method | Change |
|---|---|
| `_record_submission` | Call `AutogradeService(self.db).on_submission(submission)` after `add` and before `commit`. Include an `autograde` summary in the output. |
| `_submission_out` | Add `autograde: {status, score, max_score, run_id, spec_stale, needs_review}` (staff). For students: `{status}` only until release. |
| `list_submissions` | Allow filters `autograde_status=error|queued|done` and `needs_review=true` (done + manual criteria pending + no manual revision). |
| `grade()` | Accept the optional `from_autograde_run_id`. If it is given and the run belongs to this submission, set `source="auto+manual"` and `autograde_run_id`. The other rules are unchanged. |
| `_has_grades` | Ignore revisions where `source = "auto"` **and** `released_at IS NULL` (§15.3). |
| `upsert_rubric` | After a structural change, call `AutogradeService.on_rubric_changed(assignment)`, which marks specs stale and deletes unreleased auto drafts that reference removed criteria (§15.3). |
| `update_assignment` | Accept `autograde_mode`. Validate coverage for `auto_release`. Switching to `off` cancels queued runs (`cancel_reason="disabled"`). |
| `delete_assignment` | Cascade (runs and specs are deleted via FK). Queued jobs find no run and finish as no-ops. |
| `return_all` | Unchanged; it acts on `graded` submissions. Auto drafts with missing manual criteria are **skipped** and counted in the response (`skipped_incomplete`). |

### 15.2 Grade policy after a run (`policy.apply_grade_policy(run)`)

Let `sub` be the submission, `latest` its latest grade revision (any), and `auto_complete` mean every rubric criterion has non-null points in `run.criteria`.

1. Always: `sub.auto_score = run.score`, `sub.auto_max_score = run.max_score`, `sub.autograde_status = run.status`.
2. **Superseded attempt** (a newer attempt exists for this user and assignment): stop here.
3. **A teacher has already graded:** `latest` exists and `latest.source != "auto"`. Don't create a revision. Set `run.notes += "teacher_grade_exists"`. The UI shows "New auto result available (10/12); your grade is 11/15".
4. **A released revision exists** (from earlier auto-release) and the new auto score differs: don't create a revision. The UI shows "Auto score changed after return: 10 → 12. Review and re-return?" (D9).
5. **`review` mode** (or `auto_release` with `auto_complete` false):
   - create a revision with `source="auto"`, `graded_by=system user`, `total_points` = sum of the auto criteria, and `GradeCriterionScore` rows **only for auto criteria**, each with a comment summarising its checks ("3/4 checks passed: ✗ big_dinners — 4 rows differ");
   - `feedback` = an auto summary;
   - `final_score = None`, `released_at = None`;
   - `sub.status = "graded"` (the staff draft state; students still see "submitted");
   - `sub.score_source = "auto"`;
   - if `latest` was an unreleased auto revision, this simply becomes the newer revision. Revisions are append-only; the history shows both.
6. **`auto_release` and `auto_complete`:**
   - create the revision as above;
   - if `sub.is_late` and `late_penalty_pct > 0`: `final_score = round2(total × (1 − pct/100))`, `override_reason = f"Late penalty {pct}%"`;
   - call the existing `_release(sub, grade, now)`, which sets `final_score`, `returned` and `notify_grade`;
   - then set `sub.score_source = "auto"` (overriding `_release`'s `"manual"`; refactor `_release` to take `source`).

### 15.3 Rubric locking with auto drafts

- **Unreleased auto drafts don't count** as "has grades" (§15.1). So a teacher can still fix the rubric after enabling auto-grading.
- **On a structural rubric change** (criteria added, removed, re-keyed):
  1. delete unreleased `source="auto"` revisions of this assignment (nobody saw them);
  2. set `sub.status` back to `"submitted"` where no other revision remains;
  3. mark the active spec stale if any key it references is gone;
  4. offer "Re-run autograder" in the UI.
- **Released or teacher revisions** keep locking the rubric exactly as today.

### 15.4 What students see

| Submission state | Student sees |
|---|---|
| Queued or running | "Submitted · auto-checking…" |
| Done, not released | "Submitted" (the existing vocabulary). Optionally "Auto-checked ✓" (no score) when `visibility.show_messages = "always"`. |
| Released | The score as today, plus the per-check list, filtered: sample checks show message and diff (`expected` only if `show_expected_for_sample`); hidden checks show `passed`/`not passed` and the description only. Cell errors in the student's own cells are always shown (they're the student's code). |
| Error | "Submitted". The student never sees platform errors. Staff see them. |

### 15.5 Late penalty

- **`review` mode:** the Autograder panel shows "Late by 5 h · penalty 10% → Apply". Clicking it sets `final_score` and `override_reason` in `GradeForm`.
- **`auto_release` mode:** applied automatically (§15.2 step 6).

---

## 16. HTTP API

All paths are under `/api/v1`. "Staff" means `require_course_staff` on the assignment's course.

### 16.1 Teacher: spec management

| Method & path | Body / query | Response | Errors |
|---|---|---|---|
| `GET /assignments/{id}/autograder` | | `{mode, active: SpecOut \| null, draft: SpecOut \| null, stale: bool, stale_reasons: [], solution: {version_id, file_name, uploaded_at} \| null}` | 404 |
| `PUT /assignments/{id}/autograder` | `AutogradeSpecIn` | `SpecOut` (new draft version) | 409 `SPEC_*` (§10.2) |
| `POST /assignments/{id}/autograder/solution` | multipart `file` **or** JSON `{notebook_id}` (staff's own notebook) | `{version_id, file_name}` | 422 `NOT_A_NOTEBOOK`, 413 `NOTEBOOK_TOO_LARGE` |
| `POST /assignments/{id}/autograder/generate` | | `202 {task_id}` | 409 `NO_SOLUTION`, `TASK_IN_PROGRESS` |
| `POST /assignments/{id}/autograder/verify` | `{spec_version, acknowledge_starter?: bool}` | `202 {task_id}` | 409 `TASK_IN_PROGRESS`, `NO_SOLUTION` |
| `GET /assignments/{id}/autograder/tasks/{task_id}` | | `{status: pending\|running\|done\|failed, kind, result: GenerateResult \| VerifyReport \| null, error}` | 404 |
| `POST /assignments/{id}/autograder/apply-rubric` | `{spec_version}` | `RubricOut` | 409 `RUBRIC_LOCKED` |
| `POST /assignments/{id}/autograder/copy-from/{other_id}` | | `SpecOut` (draft) | 403 if not staff of both |
| `POST /assignments/{id}/autograder/import-exercise` | | `SpecOut` (draft) | 409 `NO_LINKED_EXERCISE` |
| `PATCH /assignments/{id}` | `{autograde_mode}` (existing endpoint, new field) | `AssignmentOut` | 409 `AUTOGRADER_NOT_VERIFIED`, `AUTO_RELEASE_NEEDS_FULL_COVERAGE` |

### 16.2 Teacher: runs

| Method & path | Body / query | Response | Errors |
|---|---|---|---|
| `POST /assignments/{id}/autograder/rerun` | `{scope: latest\|all_attempts\|errors\|stale}` | `{queued: n, skipped_in_progress: m}` | 409 `AUTOGRADER_NOT_VERIFIED`; rate limit 2/min/assignment |
| `POST /assignments/{id}/autograder/rescore` | | `{rescored: n}` | |
| `POST /submissions/{id}/autograde` | | `RunOut` (queued, priority 10) | 409 `RUN_IN_PROGRESS`, `AUTOGRADER_NOT_VERIFIED` |
| `GET /submissions/{id}/autograde` | `?history=true` | `{latest: RunOut \| null, history: [RunSummary]}` | |
| `GET /assignments/{id}/autograder/stats` | | `{checks: [{id, criterion, description, pass_rate, n, outcomes: {passed, failed, missing, error, timeout, not_run}}], criteria: [{key, mean_points, max_points}], runs: {done, error, queued}}` (latest attempt per student, done runs only) | |

### 16.3 Student

| Method & path | Body | Response | Errors |
|---|---|---|---|
| `POST /assignments/{id}/autograder/try` | JSON `{notebook_id}` or multipart `file` | `202 RunOut` (trigger try) | 409 `AUTOGRADER_NOT_VERIFIED`, `NO_SAMPLE_CHECKS`; 429 `RATE_LIMITED` (6/h per user per assignment), `AUTOGRADE_BUSY` |
| `GET /autograde/runs/{run_id}` | | `RunOut`, filtered | 404 if not owner or staff |

`GET /submissions/{id}/autograde` for the owner returns a filtered `RunOut` only when a released revision exists; otherwise `{latest: {status}}`.

### 16.4 Schemas (abridged)

```python
class CheckOut(BaseModel):
    id: str; kind: str; criterion_key: str; description: str
    visibility: Literal["sample", "hidden"]
    outcome: Literal["passed","failed","missing","error","timeout","not_run","unsupported","skipped"]
    points: float | None; max_points: float
    message: str | None            # filtered for students per §15.4
    diff: dict | None              # filtered; 'expected' removed for hidden
class CellOut(BaseModel):
    index: int; section: str | None; status: str; seconds: float
    ename: str | None; evalue: str | None; traceback: str | None; note: str | None
class RunOut(BaseModel):
    id: UUID; status: str; trigger: str; queued_at: datetime; started_at: datetime | None
    finished_at: datetime | None; duration_s: float | None; notebook_status: str | None
    score: float | None; max_score: float | None
    criteria: list[{criterion_id, key, label, points, max_points, manual}]
    checks: list[CheckOut]; cells: list[CellOut]; notes: list[{code, detail}]
    spec_version: int | None; spec_stale: bool; superseded: bool; error: str | None   # error: staff only
```

---

## 17. Frontend

### 17.1 Types and client (`api/types.ts`, `api/client.ts`)

- Add `AutogradeMode`, `AutogradeSpec`, `CheckSpec` (a union by `kind`), `RunOut`, `CheckOut`, `CellOut`, `VerifyReport`, `GenerateResult` and `TaskOut`.
- Client functions: `getAutograder`, `saveAutograder`, `uploadSolution`, `generateChecks`, `verifyAutograder`, `getAutograderTask`, `applyRubricProposal`, `copyAutograder`, `importExerciseChecks`, `rerunAutograder`, `rescoreAutograder`, `autogradeSubmission`, `getSubmissionAutograde`, `getAutograderStats`, `tryAutograder`, `getAutogradeRun`.
- Extend `SubmissionOut` with `autograde`, and `AssignmentOut` with `autograde_mode` / `autograde_ready`.

### 17.2 Components (new folder `features/autograde/`)

| Component | Where | Behaviour |
|---|---|---|
| `AutograderSetup.tsx` | `AssignmentEditor` (edit page, and the create page after the first save) as a collapsible "Auto-grading" section | Mode switch (Off / Review / Auto-return, with Auto-return disabled and a tooltip until coverage is full) → solution picker (upload, or pick from "My notebooks") → **Generate** → `CheckList` → **Verify** → `VerifyReport`. Shows the stale banner with reasons and a "Re-verify" button. |
| `CheckList.tsx` | inside Setup | Grouped by criterion (label, points, manual toggle). Each row: a plain-language description (§17.3), points input, sample/hidden toggle, enable checkbox, "Edit" (opens `CheckEditor`). Drag to move between criteria. "Add check" menu per kind. |
| `CheckEditor.tsx` | modal | A form per kind (§7). An "Advanced" tab shows the JSON for the check. Validation errors come inline from 409 `details`. |
| `VerifyReport.tsx` | inside Setup | Steps with ✓ / ⚠ / ✗ (icon **and** text), expandable details, "Acknowledge starter result" checkbox when step 5 fails. |
| `RubricProposal.tsx` | inside Setup | Diff between the current rubric and the proposal. "Apply rubric" is disabled with an explanation when the rubric is locked. |
| `AutogradeStatusChip.tsx` | submission rows (GradingWorkspace list, ToGradePage, AssignmentDetail) | queued · grading · auto-graded n/m · needs review · error · not configured. Text plus icon. |
| `AutogradePanel.tsx` | `GradingWorkspace`, above `GradeForm` | Header: score n/m, duration, spec version, "Re-run", stale and superseded badges, late-penalty hint. Then the criteria accordion with checks (outcome icon, message, `ValueDiff`), the `CellTimeline`, notes (path mapping, out-of-order, unchanged-from-starter, defined-later) and "Accept into rubric". |
| `ValueDiff.tsx` | in the panel | Scalar diff; DataFrame diff table (expected vs got, differing cells highlighted, plus a text marker for colour-blind users); figure field list. |
| `CellTimeline.tsx` | in the panel | One square per code cell (ok, error, timeout, skipped), grouped by section, with tooltip and keyboard focus. Clicking scrolls the notebook view to the cell (needs `id="cell-{index}"` anchors in the existing notebook renderer). |
| `AutogradeInsights.tsx` | `TeachingPage` Insights tab, per assignment | Horizontal bar chart of pass rate per check (sorted ascending). Clicking a bar lists the students who failed it, linking to their submission. Recharts, lazy-loaded. |
| `CheckMyWork.tsx` | `AssignmentDetail` (student) | "Check my work" button (with remaining tries per hour) → polls → sample-check results. |
| `AutogradeFeedback.tsx` | `AssignmentDetail` after release | A filtered check list per criterion, and the student's own cell errors. |

### 17.3 Plain-language check descriptions (generated client-side; server `description` wins if set)

| Kind | Template |
|---|---|
| `value` | "`{name}` matches the solution{ignoring row order}{ignoring index}" |
| `section_value` | "The result shown at the end of {section} matches the solution" |
| `function` | "`{name}()` returns the right result for {k} example(s){ + n hidden cases}" |
| `figure` | "{Section} draws a {type} chart{ with a title}{ and axis labels}{ matching the solution's data}" |
| `output` | "{Section} prints {the expected numbers \| text containing "…"}" |
| `code` | "{Section} uses `groupby`" / "doesn't use loops" / "doesn't hard-code the answer" |
| `runs` | "The notebook runs without errors" |
| `answered` | "{Section} has a written answer (≥ {n} words)" |
| `assert` | "Advanced check: {id}" |

### 17.4 Polling and states

- Poll while `status ∈ {queued, running}`: every 2 s for 60 s, then every 10 s.
- Pause polling when `document.hidden`, and resume on `visibilitychange`.
- Stop on a terminal state. Never poll more than one request in flight per run.
- Every component has loading, empty ("Auto-grading is off for this assignment"), error and stale states.
- Network errors keep the last known data and show a retry link.

### 17.5 Accessibility and responsive behaviour

- Outcome icons have `aria-label`. Tables use `<th scope>`. Timeline squares are buttons with labels.
- Diff tables scroll horizontally inside their card, never the page.
- At phone width the panel stacks above the notebook.

---

## 18. Sandbox, infrastructure and security

### 18.1 Sandbox modes (`settings.grader`, extended)

| Mode | Isolation | Where |
|---|---|---|
| `docker` | The container from §2: no network, memory/CPU/pids limits, cap-drop. **The judge runs as root inside, and the student as uid 1001** (`--user 0` with `--cap-drop ALL --cap-add SETUID --cap-add SETGID`; the judge drops the child's privileges in `preexec_fn`). The student can't read the judge's in-memory reference or signal the judge. | Developer machines, the compose stack. |
| `kubernetes` | Same as docker, as a Job (runAsUser 0 for the judge with the same two capabilities, `runAsNonRoot` false for this pod only, seccomp RuntimeDefault, read-only root fs, NetworkPolicy deny-all). The ConfigMap carries `spec.json`, the reference is mounted from a Secret, and the notebook goes in the ConfigMap (≤ 1 MiB; larger uses an `emptyDir` with an init container fetching from the API with a one-time token). | Helm production. |
| `bwrap` (new) | `bwrap --unshare-all --die-with-parent --new-session --ro-bind /usr /usr --ro-bind {nb-venv} {nb-venv} --ro-bind {datasets} /opt/opencs/datasets --bind {staging} /work --tmpfs /tmp --proc /proc --dev /dev --chdir /work/run --clearenv --setenv …`. **The home directory (with `api.env`/`worker.env` and the secrets) is not mounted.** Unprivileged user namespaces are required. | Cluster, if Stage 0 finds userns allowed. |
| `rlimit` (new; renames the dev `local` for production use) | Subprocess with the scrubbed environment, `setrlimit` (AS = memory, CPU = total + 10 s, NPROC +16, FSIZE 64 MiB, NOFILE 256, CORE 0), `start_new_session`, process-group kill, Python-level network and subprocess guards. **The same OS user can still read files the worker can read.** | Cluster fallback only, with the residual risk recorded in ADR-013. |
| `local` | As today (no limits). Development only; refused when `OPENCE_ENV=production` unless `OPENCE_ALLOW_INSECURE_GRADER=true`. | Developer machines. |

### 18.2 Stage 0 probe (`scripts/probe_sandbox.py`, run on ctl over the existing SSH tooling)

- Reports:
  - `docker` available?
  - `bwrap` installed, or installable from a wheel/static binary without root?
  - `unshare -Ur true` works?
  - `/proc/sys/kernel/unprivileged_userns_clone` and `user.max_user_namespaces`;
  - `RLIMIT_AS` enforceable?
  - cgroup memory limit of the container;
  - free disk in `/tmp`.
- Output: JSON plus a recommendation, recorded in ADR-013 and in `deploy/distributed/README.md`.

### 18.3 Cluster changes (`deploy/distributed/`)

1. **`render.py`:**
   - API envs: `OPENCE_GRADER` stays as it is for **practice** (unchanged behaviour), and a new `OPENCE_AUTOGRADE_SANDBOX` (`bwrap` or `rlimit`) is set **only in `worker.env`**;
   - `OPENCE_GRADING_WORKER_ENABLED=true` on ctl only;
   - `OPENCE_AUTOGRADE_RUNNER_DIR={ROOT}/current/notebook-image`;
   - `OPENCE_AUTOGRADE_MAX_PARALLEL=1`;
   - `OPENCE_AUTOGRADE_MAX_MEMORY_MB=384`.
2. **`deploy.sh`:**
   - ship `notebook-image/autograde/` with the release (already part of the repo tarball);
   - ensure the nb-venv on ctl has `IPython` and `pyarrow` (both are in `requirements.lock`; verify);
   - new phase `demo-autograder` (§20.4).
3. **Moving practice grading off the API nodes is a follow-up** (not required by this plan, but recommended). It would route practice evaluations through the same grading pool with `priority=15`, which changes practice from synchronous to polling. Leave it out of this plan unless the user asks.

### 18.4 Threat model (summary for ADR-013)

| Threat | docker/k8s | bwrap | rlimit |
|---|---|---|---|
| Read DB credentials and secrets | blocked (not mounted) | blocked (home not mounted) | **possible** (same uid can read `worker.env`). Mitigation: grading only on ctl; rotate the DB password after any suspected incident; the residual risk must be accepted explicitly by the project owner in ADR-013, or grading must run on a machine with Docker. |
| Network exfiltration | blocked | blocked (`--unshare-net`) | Python-level guard only (bypassable through ctypes). |
| Change another student's result | not possible (one sandbox per run, judge computes outcomes) | same | same |
| Forge own result | only through `assert` checks (§7.10) | same | same, plus kill the judge (same uid) → `harness_killed` → the run becomes `error` and the teacher grades manually |
| Read hidden cases or reference outputs | not possible (judge memory, uid split) | the judge deletes the files before spawning; memory is not shared; same uid inside the namespace → reading `/proc/<judge>/mem` needs ptrace, which is blocked by `--unshare-pid` + `PR_SET_DUMPABLE=0` on the judge | as bwrap, without the pid namespace: set `prctl(PR_SET_DUMPABLE, 0)` in the judge (blocks same-uid ptrace and `/proc/pid/mem` reads on Linux) |
| Resource exhaustion of the node | container limits | rlimits + `--die-with-parent` + process-group kill | rlimits + process-group kill |
| Fill the disk | tmpfs size limit | tmpfs + FSIZE | FSIZE + staging quota check |

---

## 19. Configuration and observability

### 19.1 Settings (`backend/app/core/config.py`, prefix `OPENCE_`)

| Setting | Default | Notes |
|---|---|---|
| `autograde_enabled` | `true` | Global kill switch. False → modes are treated as off and submit doesn't enqueue. |
| `autograde_sandbox` | `""` → falls back to `grader` | `docker`, `kubernetes`, `bwrap`, `rlimit` or `local`. |
| `autograde_runner_dir` | `REPO_ROOT / "notebook-image"` | Parent of the `autograde` package. |
| `autograde_python` | `local_notebook_python` or `sys.executable` | The interpreter for bwrap, rlimit and local. |
| `grading_worker_enabled` | = `background_workers_enabled` | |
| `autograde_max_parallel` | 1 | |
| `autograde_poll_seconds` | 2 | |
| `autograde_heartbeat_seconds` | 15 | |
| `autograde_max_attempts` | 3 | |
| `autograde_max_memory_mb` | 1024 | Upper clamp for spec `memory_mb`. |
| `autograde_default_cell_timeout_s` / `autograde_default_total_timeout_s` | 20 / 120 | |
| `autograde_reference_max_bytes` | 20 MiB | |
| `autograde_starter_max_fraction` | 0.10 | |
| `autograde_try_per_hour` | 6 | |
| `autograde_try_queue_limit` | 30 | |
| `autograde_try_retention_days` | 7 | |
| `allow_insecure_grader` | false | Required to use `local` in production. |

### 19.2 Metrics (`backend/app/core/metrics.py`)

| Metric | Labels |
|---|---|
| `opencs_autograde_runs_total` | `outcome = done/error/cancelled`, `trigger` |
| `opencs_autograde_run_seconds` (histogram) | |
| `opencs_autograde_queue_wait_seconds` (histogram, from `queued_at` to `started_at`) | |
| `opencs_autograde_queue_depth` (gauge, updated by the pool every poll) | `priority_band` |
| `opencs_autograde_check_outcomes_total` | `kind`, `outcome` |
| `opencs_autograde_sandbox_failures_total` | `reason` |

**Grafana:** a new "Autograder" row in the existing OpenCS dashboard.

**vmalert rules:**
- `AutogradeQueueStale`: the oldest queued run is older than 10 min, for 5 min;
- `AutogradeErrorRate`: more than 20% errors over 30 min.

Alerts stay UI-only, as for the existing rules.

### 19.3 Logging

- Structured log per run: `run_id`, `submission_id`, `assignment_id`, `status`, `duration`, `sandbox`, `attempt`.
- **Never log notebook source or values.**
- Sandbox stderr is kept (truncated to 4 KiB) only for `error` runs, in `run.error`.

---

## 20. Demo pack

### 20.1 Files (`content/demo/autograder/`, committed; they double as test fixtures)

```
README.md                 how the demo is built + how to run it
starter.ipynb             "Demo · Week 5 exercise sheet: restaurant tips"
solution.ipynb
submissions/A-correct.ipynb  B-different-style.ipynb  C-partial.ipynb  D-error-q3.ipynb
            E-infinite-loop.ipynb  F-hardcoded.ipynb  G-untouched.ipynb  H-windows-out-of-order.ipynb
live-upload.ipynb         a copy of C with a different student name in the first markdown cell
spec.yaml                 the verified spec (used by the seed instead of Generate, so seeding is deterministic)
expected/<archetype>.json expected per-check outcomes (used by tests)
```

Dataset: `tips/v1/tips.csv`. It is already in the catalogue, with 244 rows and the columns `total_bill, tip, sex, smoker, day, time, size`.

### 20.2 The exercise sheet (solution code; the starter has the same markdown and `...` placeholders)

| Section | Markdown prompt (abridged) | Solution | Rubric (pts) | Checks |
|---|---|---|---|---|
| Preamble | "Run this cell first." | `import pandas as pd`<br>`import matplotlib.pyplot as plt` | | |
| **Q1** Load | "Load the tips data into `tips`." | `tips = pd.read_csv("/opt/opencs/datasets/tips/v1/tips.csv")` | q1: 2 | `q1-shape` value `tips` shape_only (sample, 1); `q1-frame` value `tips` (1) |
| **Q2** Average tip % | "Store the mean tip as a percentage of the bill in `avg_tip_pct`." | `avg_tip_pct = (tips["tip"] / tips["total_bill"] * 100).mean()` | q2: 2 | `q2-value` value rtol 1e-4 (sample, 1); `q2-no-literal` code no_literal_answer (1) |
| **Q3** Filter | "Dinner parties of 4 or more → `big_dinners`." | `big_dinners = tips[(tips["time"] == "Dinner") & (tips["size"] >= 4)]` | q3: 2 | `q3-value` value ignore_index, ignore_row_order (2) |
| **Q4** Function | "Write `tip_pct(bill, tip)` returning the tip % rounded to 2 dp." | `def tip_pct(bill, tip):`<br>`    return round(tip / bill * 100, 2)`<br>`tip_pct(24.59, 3.61)` | q4: 2 | `q4-examples` function cases from the solution call (sample, 1); `q4-hidden` function hidden 20 × (`float(5,60,2)`, `float(0.5,15,2)`) (1) |
| **Q5** Group | "Show the mean bill per day (no variable needed)." | `tips.groupby("day")["total_bill"].mean()` | q5: 2 | `q5-result` section_value (2) |
| **Q6** Plot | "Bar chart of the mean tip per day, with title and axis labels." | `tips.groupby("day")["tip"].mean().plot.bar()`<br>`plt.title("Average tip by day")`<br>`plt.xlabel("Day")`<br>`plt.ylabel("Tip ($)")`<br>`plt.show()` | q6: 2 | `q6-type` figure type bar, series 1, data.match (1); `q6-labels` figure title+xlabel+ylabel (1) |
| **Q7** Interpret | "In 2–3 sentences: which day has the most generous tippers? Why might that be?" | (markdown answer) | q7: 3, manual | hint `q7-answered` answered ≥ 20 words |

**Totals:** 15 marks, of which 12 are automatic. Spec runtime: `cell_timeout_s: 10`, `total_timeout_s: 90`, `memory_mb: 384`.

### 20.3 Archetype submissions (exact deviations and expected results)

| File | Deviation from the solution | Expected outcomes | Auto score |
|---|---|---|---|
| **A** correct | None. Q7 has a 35-word answer. | All passed; Q7 hint ✓. | 12/12 |
| **B** different style | Loads with `pd.read_csv("/content/tips.csv")` (Colab path, mapped). Adds `%matplotlib inline` and `!pip install pandas` (neutralised). Q2 uses a helper `pct = tips.tip.div(tips.total_bill).mul(100)`. Q3 uses `.query("time == 'Dinner' and size >= 4")`. Q4 uses a lambda assigned to `tip_pct`. Q5 uses `tips.pivot_table(index="day", values="total_bill")["total_bill"]`. Q6 uses `fig, ax = plt.subplots()` + `ax.bar(...)` + `ax.set_*`. | All passed. Notes: `path_mapped`, `magic_neutralised` ×2. | 12/12 |
| **C** partial | Q3 uses `> 4` instead of `>= 4`. Q6 has no axis labels. Q7 is empty. | `q3-value` failed (fewer rows than the solution; the diff lists the missing parties of exactly 4); `q6-labels` failed ("xlabel missing, ylabel missing"); Q7 hint ✗. | 12 − 2 − 1 = **9/12** |
| **D** error in Q3 | Q3 uses `tips["Size"]` → `KeyError`. Everything else correct. | `q3-value` error ("Q3's code raised KeyError: 'Size' (cell 9)"); all others passed (no zeroing). | **10/12** |
| **E** infinite loop | The Q4 cell starts with `while True: pass` (a "debugging leftover"), before the `def`. | Cell 11 `timeout` (10 s); `q4-examples` and `q4-hidden` missing ("`tip_pct` isn't defined at the end of Q4; its cell timed out"); Q5 and Q6 still graded. | **10/12** |
| **F** hard-coded | Q2 `avg_tip_pct = 16.08`. Q4 `def tip_pct(bill, tip): return {(24.59, 3.61): 14.68}.get((bill, tip), 15.0)`. | `q2-value` passed (16.08 is within rtol 1e-4 of the true mean; confirm the exact value when writing `expected/F-hardcoded.json`); `q2-no-literal` **failed**; `q4-examples` passed; `q4-hidden` **failed** (0/20 cases). | 12 − 1 − 1 = **10/12** |
| **G** untouched | The starter as distributed. | Note `unchanged_from_starter`; every check missing or failed. | **0/12** ("Not attempted") |
| **H** Windows, out of order | `pd.read_csv(r"C:\Users\asha\Downloads\tips.csv")`. List-form `source`. Stored `execution_count`s are 7, 3, 9, … (out of order), with outputs kept. Correct otherwise. | All passed. Notes: `path_mapped`, `out_of_order`. | **12/12** |

`expected/<file>.json` holds exactly these outcomes. The runner tests and the E2E test both assert against them.

### 20.4 Seed script `scripts/demo_autograder.py`

```
usage: demo_autograder.py [--course CS-2410] [--include-enrolled] [--no-grade] [--remove] [--reset]
```

**Steps (idempotent):**
1. Find the course by code (default `CS-2410`, the course `scripts/seed.py` creates).
2. Upsert the system user (if the migration hasn't already).
3. **Demo students** (password `opencs-demo`, display names prefixed "Demo ·"), enrolled as students: `demo.ana@`, `demo.ben@`, `demo.chen@`, `demo.dia@`, `demo.eli@`, `demo.fay@opencs.local`.
4. **Assignment** with slug `demo-week5-tips-autograded`:
   - title "Demo · Week 5 exercise sheet: restaurant tips (auto-graded)";
   - `kind="practice"`, published;
   - `due_at` = now + 3 days;
   - `late_penalty_pct=10`, `allow_late=True`;
   - `max_points` 15;
   - `autograde_mode="review"`.
5. **Starter:** created as a staff notebook version from `starter.ipynb` and set as `starter_version_id` (the same as creating it through the editor).
6. **Rubric:** criteria q1…q7 with the points in §20.2.
7. **Solution and spec:** attach `solution.ipynb` as the solution, save `spec.yaml` as spec v1, and run **verify synchronously** (`execute_verify` called directly, not through the queue). If the sandbox is unavailable: print a warning, leave the spec as a draft, and continue with `--no-grade` semantics.
8. **Submissions** (uploads; `submitted_at` spread over the last 2 days, deterministic offsets):

   | Account | Submission |
   |---|---|
   | `student@opencs.local` | Attempt 1 = **D** (2 days ago), attempt 2 = **A** (1 day ago) — the resubmission story |
   | `student2@opencs.local` | **C** |
   | `demo.ana` | **B** |
   | `demo.ben` | **E**, marked late: the seed sets `is_late=True` and `submitted_at` = 5 h after a nominal due date on the seeded row, so the late-penalty hint shows |
   | `demo.chen` | **F** |
   | `demo.dia` | **G** |
   | `demo.eli` | **H**, left **queued and not graded**, for the live click |
   | `demo.fay` | none (shows "missing" in the list) |
   | `--include-enrolled` | every other enrolled real student gets **A** (off by default, D8) |

9. **Grading** (unless `--no-grade`): call `execute_run` directly for every queued run except demo.eli's. The demo opens on finished results.
10. **Print a summary:** accounts, URL path `/grade/<assignment_id>`, and expected scores.

**Flags:**
- `--remove`: delete the demo assignment (cascades) and the six demo students (only if they have no other submissions).
- `--reset`: `--remove`, then a fresh create.

**Safety:**
- refuses to run if the course isn't found;
- never touches other assignments;
- every created row is identifiable by slug or email.

**Make and deploy targets:**
- `make demo-autograder` → `$(PY) scripts/demo_autograder.py`;
- `deploy.sh demo-autograder` → runs it on ctl with `worker.env`.

### 20.5 Live demo script (also goes into `submission/PROJECT_GUIDE.md` when implemented)

1. **Instructor** (`instructor@opencs.local`) → Classes → CS-2410 → Classwork → "Demo · Week 5 exercise sheet".
2. **Submissions list:** chips (Auto-graded 12/12, 9/12, 10/12, 0/12 "Not attempted", Error-free, 1 Queued). Use the "Needs review" filter.
3. **Open `student2`** (C): Q3 diff (the missing parties of exactly 4), Q6 "xlabel missing". Then **Accept into rubric** → score Q7 → **Return**.
4. **Open `student`:** attempt history (D → A), and the cell timeline for attempt 1 (Q3 red, the rest green).
5. **Open `demo.chen`** (F): hard-coding caught by hidden inputs and the literal check.
6. **Open `demo.eli`** (H) → **Auto-grade now** → watch Queued → Grading… → 12/12 in about 10 s. Notes: Windows path mapped, out-of-order warning.
7. **Insights → Autograder card:** Q3 has the lowest pass rate; clicking it lists students.
8. **Setup (optional):** Edit assignment → Auto-grading → upload `solution.ipynb` → **Generate** (checks appear) → **Verify** (Solution 12/12 ✓ · Starter 0/12 ✓ · Deterministic ✓).
9. **Student view** (`student2@`): returned work with per-check feedback. On a new attempt, **Check my work** shows the sample checks only.
10. **Live upload:** as `demo.fay`, upload `live-upload.ipynb` → it appears in the instructor list, auto-graded.

---

## 21. Edge-case catalogue

Each row needs a test (§22). IDs are referenced in test names (`test_F03_nbformat3_converted`).

### 21.1 Submission formats (F)

| ID | Case | Expected behaviour | Handled in |
|---|---|---|---|
| F-01 | nbformat 4.0–4.5, with or without cell ids | Graded normally. | normalize |
| F-02 | `source` as a list of strings | Joined. | normalize |
| F-03 | nbformat 3 upload | Converted to v4 at upload (`uploads.py`: `nbformat.reads(as_version=4)` when `nbformat == 3`). Stored converted, with `metadata.opencs.converted_from = 3`. Note on the run. | uploads + normalize |
| F-04 | nbformat 1/2 | Upload refused (`UNSUPPORTED_NOTEBOOK_VERSION`, 422) with a message to re-save in Jupyter. | uploads |
| F-05 | Outputs present (images, HTML, huge) | Stripped before staging. The size cap applies to code only. | staging |
| F-06 | Empty notebook (0 cells) | `done`, every check `missing`, note `empty_notebook`. | judge |
| F-07 | Untouched starter | `unchanged_from_starter` → "Not attempted" chip. | normalize |
| F-08 | Over the code limits (§6.5) | `too_large` → every check `not_run`, message. | normalize |
| F-09 | R / Julia / other kernel | `wrong_language` → 0 + teacher flag. | normalize |
| F-10 | Python 2 kernel metadata | Note `python2_notebook`. Syntax errors per cell. | normalize |
| F-11 | No kernel metadata (some exporters) | Python is assumed. | normalize |
| F-12 | Colab metadata, `colab` cell fields, `#@title` forms | Ignored. Form fields are plain comments. | normalize |
| F-13 | Kaggle metadata, `/kaggle/input` paths | Resolver maps by basename. | resolver |
| F-14 | VS Code / JupyterLab cell ids and attachments | Attachments ignored. | normalize |
| F-15 | Non-UTF-8 or invalid surrogates in source | Upload validation already rejects invalid JSON. Lone surrogates are replaced (`errors="replace"`) and noted. | normalize |
| F-16 | CRLF line endings | Normalised to `\n` before transform. | normalize |
| F-17 | Tabs and spaces mixed | Natural `TabError` → `syntax_error` for that cell. | student |
| F-18 | Raw cells | Ignored. | normalize |
| F-19 | Markdown with embedded code fences | Not executed. Used for sections and answers only. | sections |
| F-20 | Notebook with widgets state metadata | Ignored. Widget calls run; widgets display nothing. | shim |
| F-21 | `.ipynb` that is actually a `.py` renamed | Rejected at upload (invalid JSON). | uploads |
| F-22 | Duplicate cell ids | nbformat normalisation fixes them at upload (existing `normalize`). | uploads |

### 21.2 Execution (X)

| ID | Case | Expected behaviour |
|---|---|---|
| X-01 | `SyntaxError` in one cell | That cell is `syntax_error`. Later cells still run; names from that cell are missing. |
| X-02 | Runtime error mid-notebook | The cell is `error`; execution continues; partial credit. |
| X-03 | `NameError` because of out-of-order authoring | `error` with note `defined_later:<cell>`, plus the run note `out_of_order` when the stored counts show it. |
| X-04 | Infinite loop | Cell `timeout` after `cell_timeout_s`; execution continues. |
| X-05 | Loop that swallows `BaseException` | The backup alarm fires 1 s later. If still stuck, the student process is killed: remaining sections `not_run`, reason `cell_unstoppable:<index>`. |
| X-06 | Total budget exceeded | Process-group kill; the evaluated part is kept; the rest `not_run` (`total_timeout`). |
| X-07 | `sys.exit()`, `exit()`, `quit()` | The cell is `error` (`exit_called`); execution continues. |
| X-08 | `os._exit()` / `os.kill(os.getpid(), 9)` | Process died → partial evaluation (`process_died` at cell N). |
| X-09 | Memory bomb | `MemoryError` → cell error; or OOM kill → `process_died`, note `out_of_memory` (rc −9 with peak RSS near the limit). |
| X-10 | Fork bomb / many subprocesses | NPROC / pids limit → `BlockingIOError` or `SubprocessDisabledError` → cell error. |
| X-11 | Huge print loop | Output capped; the cell continues until done or timeout. |
| X-12 | `input()` | `StdinNotAvailableError`, unless `runtime.inputs` is given. |
| X-13 | Network call (`requests.get`, `pd.read_csv(url)`) | `NetworkDisabledError`, except URL → dataset mapping (§6.8). |
| X-14 | `!pip install x` / `%pip install x` | Neutralised + note. If `x` is then missing → `ModuleNotFoundError` → message "x isn't available in the course environment". |
| X-15 | `import` of a missing library | Cell error. Checks that depend on it get the note "library not available". |
| X-16 | `%%capture`, `%%time`, `%%timeit` | Body executed (timeit body once). |
| X-17 | `%%bash`, `%%html`, `%%javascript`, `%%sql` | Skipped with note `cell_magic_skipped`. |
| X-18 | `%run other.ipynb`, `%load` | Not supported → note; the cell is a no-op. |
| X-19 | `%cd`, `os.chdir` | `%cd` is a no-op with a note. `os.chdir` is allowed (confined to the sandbox); the resolver uses absolute paths, so it keeps working. |
| X-20 | `?obj`, `obj??`, `help()` | No-op / printed help (capped). |
| X-21 | `display()` with no import | Provided by the shim (as in Jupyter). |
| X-22 | `plt.show()` with no figure | No-op. |
| X-23 | Random numbers without a seed | Seeded globally (seed 0). Notebooks that reseed are respected. Verify step 3 catches nondeterminism. |
| X-24 | Time-dependent code (`datetime.now()`) | Verify step 3 flags it; checks on such values need tolerance or must be removed. |
| X-25 | Threads still running at the end | Ignored; `os._exit` after flush. |
| X-26 | Very deep recursion | `RecursionError` → cell error. A C-stack overflow segfault → `process_died`. |
| X-27 | Student defines `print`, `len`, `open` | Allowed (their namespace). The judge doesn't use their namespace. Asserts may be affected (documented). |
| X-28 | Student writes `###OPENCE_AUTOGRADE###…` to stdout | Irrelevant: the student's stdout is a pipe to the judge, not the sandbox stdout. |
| X-29 | Student reads `/work/spec.json` | Already deleted before the spawn. |
| X-30 | Student kills the judge (`os.kill(os.getppid())`) | docker/k8s/bwrap: blocked (uid or pid namespace). rlimit: possible → no result → run `error`, note `harness_killed`, teacher alerted. |
| X-31 | Student modifies the dataset files | Read-only mount (docker/k8s/bwrap). rlimit: the dataset dir is read-only for the grading user (deploy sets mode 0555, files 0444). |
| X-32 | Student writes outside `run/` | Confined (tmpfs or bind). rlimit: `FSIZE` cap and the staging dir is deleted afterwards; writing elsewhere in the home dir is possible, which is part of the documented rlimit risk. |
| X-33 | Notebook calls `get_ipython().run_line_magic(...)` explicitly | Shim handles it the same way as transformed magics. |
| X-34 | `from IPython.display import display, HTML, Markdown` | Imports work (IPython is installed); `display` is patched to the recorder. |
| X-35 | `tqdm` progress bars | ANSI and `\r` handling; output capped. |
| X-36 | `warnings.filterwarnings("error")` | Respected (the student's choice); may raise in their own cells only. |
| X-37 | `pd.set_option(...)` global changes | Student process only; doesn't affect the judge's comparison. |
| X-38 | `matplotlib.use("TkAgg")` | Raises/ignored under Agg (patched `matplotlib.use` to keep Agg, note). |
| X-39 | Seaborn plots | Graded as matplotlib (§7.6). |
| X-40 | plotly / altair figures | `unsupported` for figure checks, note `non_matplotlib_chart`. |
| X-41 | Cells relying on Jupyter's `_`, `__`, `Out[3]` | `Out`/`_` are not provided → `NameError` → cell error with hint "Out[] isn't available when the notebook runs top to bottom". |
| X-42 | Code at module level that's slow but correct (e.g. 60 s) | `cell_timeout_s` from the spec. Verify warns teachers whose solution is close to the limit. |

### 21.3 Data and files (DF)

| ID | Case | Expected behaviour |
|---|---|---|
| DF-01 | Correct course path `/opt/opencs/datasets/tips/v1/tips.csv` | Works in docker/k8s/bwrap (mounted there). In rlimit/local, `localize_source` rewrites the authored literals (as in v1) and the resolver catches the rest. |
| DF-02 | Relative `tips.csv`, `./data/tips.csv`, `../tips.csv` | Symlink in `run/` covers `tips.csv`; the resolver maps the others. |
| DF-03 | Windows absolute path | Mapped by basename (note). |
| DF-04 | Colab `/content/drive/MyDrive/x/tips.csv` | Mapped by basename. |
| DF-05 | URL to a course dataset | Mapped (note). |
| DF-06 | Unknown file | `FileNotFoundError` with the "not one of this assignment's data files" hint. |
| DF-07 | Same basename in two datasets | First listed in the spec wins; note `path_ambiguous`. |
| DF-08 | Case differs (`Tips.CSV`) | Case-insensitive match. |
| DF-09 | Student saves and re-reads their own file | Works (`run/` writable). |
| DF-10 | Excel / parquet datasets | Mapped the same way. Library availability is checked at Verify (step 7). |
| DF-11 | Compressed `tips.csv.gz` asked for but only `tips.csv` exists | No mapping (different basename) → `FileNotFoundError` with the hint. |

### 21.4 Values and checks (V)

| ID | Case | Expected behaviour |
|---|---|---|
| V-01 | Float within tolerance | passed. |
| V-02 | NaN vs NaN | passed (`nan_equal`). |
| V-03 | `True` vs `1` | failed ("expected int, got bool") unless the reference is a bool. |
| V-04 | numpy scalar vs Python scalar | Compared as numbers. |
| V-05 | list vs tuple | passed unless `strict_type`. |
| V-06 | DataFrame with columns in a different order | passed (`check_like`). |
| V-07 | DataFrame with a different index after filtering | passed only with `ignore_index` (Generate sets it, §11.4). |
| V-08 | int64 vs float64 column | passed (`check_dtype=False`). |
| V-09 | Object column with mixed types | Arrow fallback to string, note; compared as strings. |
| V-10 | MultiIndex rows or columns | Arrow keeps the row MultiIndex; columns flattened with a note; comparison on flattened labels. |
| V-11 | Duplicate column names | JSON split fallback; compared positionally. |
| V-12 | Series vs single-column DataFrame | failed with "expected Series, got DataFrame (1 column)", unless `coerce` (DataFrame with 1 column → Series) is on, which it is by default. |
| V-13 | Very large DataFrame (> 25 MiB) | `too_large` → `unsupported` → failed. Verify blocks it on the solution side. |
| V-14 | Name is a function/class where a value is expected | failed ("expected DataFrame, got function"). |
| V-15 | Name redefined later in the notebook | Snapshot at the section end (`at`) keeps the right value. |
| V-16 | Name defined only inside a function or `if __name__` | Missing at module level → missing. |
| V-17 | Timezone-aware vs naive timestamps | failed with "timezone mismatch". |
| V-18 | Categorical vs object strings | passed (`check_categorical=False`). |
| V-19 | Dotted name `model.coef_` | `getattr` chain in the student process. Missing attribute → missing. |
| V-20 | Function returns a different type on some hidden inputs | Per-case failure message for the first failing case (inputs shown only for sample cases). |
| V-21 | Function mutates its input | Detected only with `check_mutation`. |
| V-22 | Function prints instead of returning | Hint message (§7.4). |
| V-23 | Function too slow on a hidden case | Case `timeout`; the other cases still run. |
| V-24 | Function raises for hidden input the reference handles | Case `error` with the exception name. |
| V-25 | `section_value` with a trailing `;` | Still captured. |
| V-26 | `section_value` where the student prints instead of evaluating | Fallback match on the displayed repr (§7.2). |
| V-27 | Figure drawn with `fig, ax = plt.subplots()` then `ax.bar` | Graded the same way. |
| V-28 | Figure closed with `plt.close()` before the section end | Snapshot on close. |
| V-29 | Two figures in a section where one is expected | `count` unset → any figure that matches passes. |
| V-30 | `barh` where `bar` is expected | failed ("expected vertical bars, got horizontal"), unless `type: any_bar`. |
| V-31 | Bars in a different order (sorted by value) | `data.match` compares by label → passed. |
| V-32 | Output check with locale thousands separators | Removed in `numbers` mode. |
| V-33 | Regex that's catastrophic | Spec validation length limit + 1 s timeout via the `regex` module (or `re` in a worker thread with a timeout) → check `error` ("check pattern timed out"), staff-visible. |
| V-34 | `no_literal_answer` with a value like `100` | Excluded by the trivial-literal rule. |
| V-35 | `assert` check that imports something missing | Check `error` with the message; Verify catches it on the solution. |

### 21.5 Sections (S)

| ID | Case | Expected behaviour |
|---|---|---|
| S-01 | Student deleted the "Q3" heading | `section_not_found:q3` → exports at `end`. |
| S-02 | Student added extra cells within Q3 | Included in Q3 (span semantics). |
| S-03 | Student moved Q4 before Q3 | Each section snapshot at its own end. Dependencies may break (natural errors). |
| S-04 | Duplicate "Q2" heading | First wins; note. |
| S-05 | Heading styles: `## Question 2`, `**Q2.**` in bold, `Exercise 2:`, `Task 2 -` | The regex covers `#` headings. Bold-only text without `#` is matched by an extra rule for a line starting with `**Q2` (add it to the default regex). |
| S-06 | Sub-parts "Q2a", "Q2b" | Separate sections `q2a`, `q2b`. A spec on `q2` matches `q2`, plus `q2a`/`q2b` combined when `q2` itself is absent (prefix fallback, note). |
| S-07 | No markers anywhere, spec uses sections | All exports at `end`, note `no_sections_found`. Values are often still right. |
| S-08 | Tags present and headings disagree | Tags win. |

### 21.6 Workflow, grades and concurrency (W)

| ID | Case | Expected behaviour |
|---|---|---|
| W-01 | Submit while auto-grading is off | No run; `autograde.status = null`. |
| W-02 | Mode on but no verified spec | No run; staff see "Not configured". |
| W-03 | Resubmit while the previous attempt is queued | The previous run is cancelled (`superseded`). |
| W-04 | Resubmit while the previous attempt is running | It finishes; stored as superseded; no draft. |
| W-05 | Teacher graded manually before the run finished | Run stored; no revision; "new auto result available" banner. |
| W-06 | Re-run after return with a changed score | No silent change; banner + re-return path (D9). |
| W-07 | Re-run while a run is pending | 409 `RUN_IN_PROGRESS` (single) / skipped (bulk). |
| W-08 | Spec saved while runs are queued | Runs use the active verified spec at start (D11). A new draft doesn't affect them. |
| W-09 | Rubric criterion removed after auto drafts | Unreleased auto drafts deleted, spec stale, "Re-verify" prompt (§15.3). |
| W-10 | Rubric `max_points` changed | Scaling at score time; `rescore` endpoint for stored runs. |
| W-11 | Assignment deleted mid-run | The run's commit finds no row → discarded silently; job done. |
| W-12 | Submission deleted (cascade) mid-run | Same. |
| W-13 | Worker crashes mid-run | Heartbeat expires → re-queued; `attempt+1`; fencing prevents a double store. |
| W-14 | Two workers claim the same job | Prevented by `SKIP LOCKED` (Postgres) and the guarded status update (SQLite). |
| W-15 | Sandbox down for an hour | Runs stay queued with backoff; queue alert fires; nothing becomes `error` until `autograde_max_attempts` (3) is reached. |
| W-16 | Auto-release + late submission | Penalty applied via `final_score` + reason. |
| W-17 | Auto-release requested but a manual criterion exists | 409 `AUTO_RELEASE_NEEDS_FULL_COVERAGE`. |
| W-18 | Mode switched to off with queued runs | Cancelled (`disabled`). |
| W-19 | Archived assignment | Submissions are closed anyway. Re-runs are still allowed for staff. |
| W-20 | Return all with incomplete auto drafts | Skipped and counted (`skipped_incomplete`). |
| W-21 | TA vs instructor permissions | Both are course staff and may do everything here (the existing model). Students get 403/404. |
| W-22 | Student requests another student's run | 404 (no existence leak). |
| W-23 | Try rate limit exceeded | 429 with `retry_after`. |
| W-24 | Try while the queue is busy | 429 `AUTOGRADE_BUSY`. |
| W-25 | Late penalty with an existing teacher override | The teacher's revision wins; the auto policy never overwrites it. |
| W-26 | System user appearing in lists | Excluded (§13.3). |
| W-27 | Practice exercises | Unchanged. |

### 21.7 Spec and setup (G)

| ID | Case | Expected behaviour |
|---|---|---|
| G-01 | Solution has a failing cell | Generate refused with the list of failing cells. |
| G-02 | Solution has no sections | Diff-based synthetic tasks + optional marker insertion into the starter. |
| G-03 | No starter | All names count as new; the starter gate is skipped with a warning. |
| G-04 | Solution value not exportable | Listed in the report; no check proposed. |
| G-05 | Function without example calls | Proposed, unselected, with a warning. |
| G-06 | Starter already passes some checks | Verify step 5 fails → acknowledge or edit. |
| G-07 | Nondeterministic solution | Verify step 3 fails per check. |
| G-08 | Solution imports a library missing in the sandbox | Verify step 7 fails. |
| G-09 | Hidden generator produces invalid inputs (division by zero) | Verify step 2 fails with the case → teacher adjusts the range. |
| G-10 | Copy-from with different criterion keys | Remapped by position; report the dropped ones. |
| G-11 | Imported exercise tests | Become asserts + the trust warning. |
| G-12 | Teacher edits the generated spec into an invalid state | `PUT` returns 409 with field-level `details` for inline errors. |

---

## 22. Testing plan

### 22.1 Runner (in the notebook environment)

`notebook-image/autograde/tests/` runs with `make test-autograde-runner` (`.venv-notebook/bin/python -m pytest notebook-image/autograde/tests`). In CI, the content job's environment already has the pinned stack. Add the target to `.github/workflows/ci.yml`.

| File | Covers |
|---|---|
| `test_normalize.py` | F-01…F-22, D12 transforms (every magic in X-14…X-20, X-33) |
| `test_sections.py` | S-01…S-08, regex corpus |
| `test_execution.py` | X-01…X-13, X-21…X-42 (one tiny notebook per case, built in code) |
| `test_resolver.py` | DF-01…DF-11 |
| `test_compare.py` | §8 table: one parametrised case per row + V-01…V-18 |
| `test_checks_*.py` | Each kind: pass/fail/missing/error/timeout, plus V-19…V-35 |
| `test_protocol.py` | Malformed student messages, oversized lines, bad file names, killed child |
| `test_security.py` | X-27…X-32 escapes (spec deleted, the marker can't be forged, ptrace blocked where possible) |
| `test_zoo.py` | Every notebook in `tests/zoo/` (≈ 45 files: the F/X/DF cases plus the demo archetypes) graded against `expected/*.json`. Determinism: each graded twice, identical results. |

### 22.2 Backend (`backend/tests/`)

| File | Covers |
|---|---|
| `test_autograde_scoring.py` | §9: rounding, all_or_nothing, proportional, manual, drift, platform failure |
| `test_autograde_spec.py` | §10.2 validation codes, versioning, stale detection, compile_for_runner never includes points or hidden cases |
| `test_autograde_runs.py` | Flow A/B with a `FakeAutogradeSandbox` returning canned result lines: enqueue in the same transaction (rollback → no job), superseded, idempotency, failure classification table, retries, heartbeat reclaim and fencing |
| `test_autograde_policy.py` | §15.2 every branch, §15.3 rubric lock behaviour, late penalty, return_all skipping |
| `test_autograde_api.py` | Every endpoint: permissions (staff/student/other course), visibility filtering (§15.4), rate limits, 409 codes |
| `test_autograde_generate.py` | §11 with canned probe JSON: ranking, compare inference, rubric proposal, copy/import |
| `test_autograde_verify.py` | §12 every step with canned results |
| `test_autograde_demo_seed.py` | `demo_autograder.py --no-grade` on SQLite: idempotent (run twice), `--remove` cleans up, `--include-enrolled` off by default |
| `test_migrations.py` | Updated: upgrade/downgrade with the new migration; the system user is created |
| `test_jobs.py` | Updated: the main worker never claims `autograde_*`; priority ordering |
| `test_acceptance.py` | Updated: the demo content files exist and are valid notebooks |

**Integration** (marked `@pytest.mark.sandbox`, skipped when `OPENCE_GRADER` is unavailable): real runner via the `local` sandbox on the demo archetypes; asserts the §20.3 scores.

### 22.3 Frontend (`frontend/src/test/`)

| File | Covers |
|---|---|
| `autograde-panel.test.tsx` | Renders each outcome, diff tables, timeline click → scroll call, Accept into rubric pre-fills GradeForm, stale/superseded banners |
| `autograde-setup.test.tsx` | Mode switch rules, Generate → CheckList, edit check, Verify report states, rubric proposal locked state |
| `autograde-student.test.tsx` | Status chip vocabulary, Check my work polling + rate-limit message, feedback filtering (hidden checks hide expected) |
| `autograde-insights.test.tsx` | Chart data mapping, click lists students |

### 22.4 End to end

`scripts/e2e/autograder.cjs` (puppeteer-core, the same approach used for the previous features) runs the §20.5 demo script against a local stack after `make demo-autograder`:
- asserts the scores shown in the list match §20.3;
- clicks "Auto-grade now" on demo.eli and waits ≤ 60 s for 12/12;
- runs Accept → Return;
- checks the student view.

Screenshots are saved for the PR.

### 22.5 Load

Extend `make loadtest` with a scenario where 60 uploads of archetype C arrive within 1 minute. Measure the queue drain time and the API p95 during the drain (N1, N3).

---

## 23. Stages, tasks and acceptance criteria

Each stage is one PR (or more) into `feature/autograder`. Tick each task in the PR description.

### Stage 0: Groundwork (1–2 days)

- [ ] `scripts/probe_sandbox.py`. Run it on ctl and record the result in `docs/ADR/013-autograding.md` (draft ADR with D1–D12 and §18.4).
- [ ] `BwrapSandbox`, `RlimitSandbox` and the `autograde_sandbox` setting, plus the production refusal of `local` without `allow_insecure_grader`.
- [ ] nbformat 3 upload conversion (F-03) and the v1/v2 refusal (F-04).
- [ ] Settings (§19.1) with defaults. Nothing uses them yet.

**Acceptance:**
- the probe output is committed in the ADR;
- `test_notebook_uploads.py` covers F-03 and F-04;
- the existing tests are green.

### Stage 1: Runner v2 (4–5 days)

- [ ] Package (§6.1), modes `grade`/`reference`/`probe`, the protocol, normalisation, sections, the execution loop, guards, resolver, exporters, all check kinds, comparison rules, result writer.
- [ ] Runner tests + the zoo (§22.1), including the demo archetypes from §20 (write the demo content now).
- [ ] Dockerfile: copy the package, add `PYTHONPATH` for the runner command. `make build-image` passes the smoke tests.

**Acceptance:**
- `make test-autograde-runner` is green;
- every archetype's outcomes match `expected/*.json`;
- determinism: zoo graded twice gives identical results;
- the security tests pass in `docker` mode.

### Stage 2: Data model, service, worker (2–3 days)

- [ ] Migration (§13) and models; the system user.
- [ ] `AutogradeService` run paths, `scoring.py`, `policy.py`, `GradingWorkerPool`, heartbeat/fencing, the `JobWorker` exclude filter, priorities.
- [ ] `GradingService` changes (§15.1).
- [ ] Metrics (§19.2).

**Acceptance:**
- `test_autograde_scoring/runs/policy` are green;
- a manual run with `OPENCE_GRADER=local` grades a real upload end to end (via the API + worker), with the result in the DB;
- the submit p95 is unchanged (measure with the existing loadtest scenario).

### Stage 3: Generate and Verify (3 days)

- [ ] `generate.py`, `verify.py`, the reference bundles (`AutogradeBlob`), copy/import, the task endpoint.

**Acceptance:**
- Generate on the demo `solution.ipynb` + `starter.ipynb` proposes the checks in §20.2 (the same kinds and names; points may differ before scaling);
- Verify passes on it and fails with a clear step message on the deliberately broken fixtures (G-01…G-09).

### Stage 4: API + Teacher UI (3–4 days)

- [ ] Endpoints §16.1–16.2 and `docs/API.md`.
- [ ] Components §17.2 (Setup, CheckList, CheckEditor, VerifyReport, RubricProposal, StatusChip, Panel, ValueDiff, CellTimeline, Insights).

**Acceptance:**
- the frontend tests are green;
- an instructor can, with no hand-written code, take a new assignment from "Off" to verified "Review" mode using only the solution notebook;
- a screenshot of every panel state.

### Stage 5: Student UI (1–2 days)

- [ ] Endpoints §16.3, status chips, Check my work, the feedback view, visibility filtering.

**Acceptance:**
- the student tests are green;
- hidden checks never expose expected values (an API test asserts the absence of the field);
- rate limits work.

### Stage 6: Demo pack (2 days)

- [ ] `scripts/demo_autograder.py` (§20.4), `make demo-autograder`, the `deploy.sh demo-autograder` phase, `content/demo/autograder/README.md`.
- [ ] Add the §20.5 script to `submission/PROJECT_GUIDE.md`.
- [ ] `scripts/e2e/autograder.cjs`.

**Acceptance:**
- on a fresh clone, `make migrate && make seed && make demo-autograder` produces the §20.3 scores;
- the E2E script passes;
- running the seeder twice changes nothing;
- `--remove` leaves no demo rows.

### Stage 7: Hardening, docs, release (2 days)

- [ ] Load test (§22.5), vmalert rules, the Grafana row.
- [ ] ADR-013 final, `docs/ARCHITECTURE.md` diagram update, `docs/OPERATIONS.md` (runbook: queue stuck, sandbox down, re-verify, rerun all), a teacher guide page ("How auto-grading works").
- [ ] Cluster rollout: render + deploy, run the probe-chosen sandbox, seed the demo, run the E2E against the cluster URL.

**Acceptance:**
- N1–N7 are measured and recorded in ADR-013;
- the demo works on the cluster;
- CI is green.

---

## 24. Effort, risks and open questions

### 24.1 Effort

| Stage | Days | Depends on |
|---|---|---|
| 0 Groundwork | 1–2 | — |
| 1 Runner v2 + zoo + demo content | 4–5 | 0 |
| 2 Model, service, worker | 2–3 | 1 (the result format only) |
| 3 Generate + Verify | 3 | 1, 2 |
| 4 API + Teacher UI | 3–4 | 2, 3 |
| 5 Student UI | 1–2 | 2 |
| 6 Demo pack + E2E | 2 | 3, 4, 5 |
| 7 Hardening, docs, rollout | 2 | all |
| **Total** | **18–23 working days** | |

Stages 1 and 2 can overlap once §6.11 (result format) is frozen. Freeze it on day 1 of Stage 1.

### 24.2 Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| No unprivileged namespaces on the lab containers → rlimit only | Medium | The Stage 0 probe decides this early. ADR-013 records the residual risk. Grading runs only on ctl. Alternative: run the grading worker on a machine with Docker (a developer laptop for the demo). |
| False negatives on unusual but correct answers | Medium | `section_value` (name-independent), tolerant compare defaults, review mode by default, per-check pass rates expose bad checks, re-run after a fix. |
| 512 MiB nodes and pandas memory | Medium | 384 MiB cap per student process, parallel = 1, Verify measures the solution's peak RSS (warn when > 60% of the cap). |
| IPython transformer differences from v1 | Low | Fallback path + zoo tests covering every magic form. |
| Arrow conversion edge cases | Medium | Ordered fallbacks (§6.10), with zoo tests for mixed object, MultiIndex and duplicate columns. |
| Teacher distrust of auto scores | Medium | Evidence per check, cell timeline, review mode, the "Spec changed" / "New auto result" banners. Nothing changes silently. |
| Scope creep (plotly, R, AI grading) | Medium | Non-goals (§3.3). |

### 24.3 Open questions (non-blocking; defaults are in place)

1. Should practice grading move onto the grading worker pool (asynchronous) in a follow-up? Default: no, not in this plan.
2. Should students see their auto score before release, in `review` mode? Default: no (D2 / §15.4).
3. Should "Check my work" also be available after the due date? Default: yes, if late submissions are allowed.
4. Should try runs be stored longer, for analytics on student iteration? Default: 7 days.
