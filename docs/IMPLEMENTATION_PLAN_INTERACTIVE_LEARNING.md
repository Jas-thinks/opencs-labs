# Implementation Plan: Interactive Learning, Book-Based Curriculum, Dashboards and Teacher Tools

**Status:** plan for review. Nothing has been implemented yet.
**Baseline:** `main` at `2af5039`. The only local change is the uncommitted one-line `scripts/seed.py` fix.
**Goal:** a person learning **independently** can work through complete data analysis by following *Python for Data Analysis* (Wes McKinney, 2nd ed., O'Reilly 2017). They read short explanations and **edit and run code directly on the page** in every stage, then practise in a LeetCode/GfG-style sandbox. Teachers get the same interactivity for grading and insights.

---

## 0. What exists today (verified)

| Area | Current state | Gap |
|---|---|---|
| **Learn** | 13 modules, 21 lessons, 7 stages per lesson (explore, understand, inspect, execute, visualize, debug, practice). Stage tabs in `LessonPage.tsx:103-114`; code blocks are **static `<pre>`** (`Blocks.tsx:161-169`); outputs are pre-written text. | Nothing is runnable on the page. Only "Open in Notebook" executes code. |
| **Curriculum source** | Own syllabus that extends into ML (trees, XGBoost, model evaluation). | Doesn't follow the book. |
| **Practice** | 22 exercises: open a practice notebook, then "Run checks" (server grader runs `python_assertions`). | No in-page editor; every attempt needs a notebook server (8 slots in total). |
| **Datasets** | Cluster lists 9. The local install listed **0**. | **Bug:** `REPO_ROOT` in `backend/app/core/config.py:27` resolves to `backend/` (`parents[2]`), so the default `dataset_serving_dir` is `backend/datasets/serving`, which doesn't exist. The seed then **skips every dataset silently**. The same bug affects the `local_notebooks_dir` and `grade_runner_path` defaults. The cluster works only because it sets the path explicitly. |
| **Lesson charts** | `Chart.tsx` supports scatter, bar and line. | 6 authored charts (histogram ×3, box ×3) **render nothing**. |
| **Student Progress** | `DashboardPage.tsx`: KPIs, tables, progress bars, a trend as a *list*. | No graphs; not interactive; ignores lesson progress and practice attempts entirely (analytics use only grading and sessions). |
| **Teacher grading** | Read-only notebook view and "Download .ipynb". | No one-click way to **open and run** the submission. |
| **Assignment rubric** | Created as a single "Overall" criterion; the rubric builder appears only *after* saving, on the edit page; once submissions exist the structure is locked (both live assignments have submissions, which is why they look "fixed at 3"). | Teacher can't define criteria and total marks **while posting**. |
| **Teacher Insights** | `TeachingPage.tsx`: KPIs, distribution as *text*, progress bars. | No graphs; not interactive. |
| **Frontend deps** | react, react-dom, react-router-dom only. | No code editor, no in-browser Python, no chart library. |
| **"Open in Notebook"** | `POST /learning/lessons/{slug}/launch`. | **Keep unchanged (requirement).** |

---

## 1. Key architectural decision: run Python in the browser (Pyodide)

**Recommendation: Pyodide (CPython compiled to WebAssembly) in a Web Worker** for every on-page code cell (Learn, Debug, Practice sandbox, teacher quick-run).

Why this is the right call for *this* deployment:
- **Zero server cost.** Each container has 1 CPU and 512 MiB, and the cluster has only **8 notebook slots**. If every lesson cell needed a kernel, ten learners would exhaust capacity. Pyodide runs on the learner's own machine, so on-page execution scales with the number of learners, not with our servers.
- **It ships the libraries the book uses:** numpy, pandas, matplotlib, plus scipy, statsmodels and scikit-learn for chapter 13.
- **Fast after first load,** and fully isolated from our servers. A learner can't affect anyone else.
- **Server-side execution stays** where it belongs: "Open in Notebook" (full JupyterLab), authoritative practice grading, and teachers running submissions in a real kernel.

Costs and how they're handled:

| Cost | Mitigation |
|---|---|
| First load is about 10–15 MB compressed (core plus numpy, pandas, matplotlib) | **Self-host** a pinned Pyodide on the edge with `immutable` caching (downloaded once per browser). Lazy-load only when a page has runnable cells. Show a progress indicator. Warm the worker on lesson open. |
| Infinite loops | Each cell has a time limit; **Stop** terminates and restarts the worker. Stdin is disabled. |
| Fidelity differences from CPython | CI runs every lesson snippet in **both** the notebook environment and Pyodide, and fails on divergence (Stage 3). |
| Datasets | Mount files from `/datasets/<slug>/v<N>/<file>` (served by the edge, read-only) into the worker's virtual filesystem on demand. |
| Untrusted HTML output (`df` repr, plots) | Reuse the existing safe renderer: `text/html` in a `sandbox=""` iframe, images as data URIs (`NotebookView`). |

Alternatives considered:
- **Server kernels per cell:** rejected (capacity).
- **JupyterLite:** heavier, a full IDE rather than an inline cell.
- **Third-party sandboxes (Judge0 and similar):** an external dependency, data leaves campus, and they lack the data-science stack.

**Editor: CodeMirror 6** (Python mode, about 150 KB gzipped, lazy-loaded). It gives syntax highlighting, line numbers, Ctrl/Cmd+Enter to run, Tab indentation, copy, reset and read-only ranges. Monaco (about 2 MB) is rejected as too heavy.

**Charts: Recharts,** lazy-loaded only on dashboard routes (about 100 KB gzipped). It provides tooltips, legends, brush/zoom, responsiveness and accessibility. Lesson charts stay on the existing dependency-free `Chart.tsx`, which gains histogram and box.

---

## 2. Stages

Each stage is shippable on its own, goes through CI, and deploys through the approval-gated pipeline.

### Stage 0: Fixes and hygiene (small, first)
1. **Datasets bug:** set `REPO_ROOT = parents[3]` in `config.py`; check the three defaults that use it.
   - **Seed:** fail loudly if *zero* datasets verify, and print a summary of skipped datasets.
   - **`/ready`:** report `datasets: N`.
   - **Monitoring:** add a `DatasetCatalogueEmpty` alert.
2. **Reseed datasets on the cluster:** a dataset-only upsert command. NYC taxi is now buildable from CI artifacts, so the catalogue reaches 10.
3. **`Chart.tsx`:** add `histogram` and `box` renderers so the 6 broken lesson charts draw.
4. **Book PDF hygiene:** add the PDF to `.gitignore`. It must never be committed or served (it's a PDFDrive copy).
5. **Commit the `seed.py` model-registry fix.**
6. Tests for each fix.

*Exit:* a fresh local install and the cluster both show the full dataset catalogue, and all lesson charts render.

### Stage 1: Interactive code runtime (foundation)
**Frontend:**
- **`runtime/pyodideWorker.ts`:**
  - Loads a pinned Pyodide from `/pyodide/<version>/` and preloads numpy, pandas and matplotlib (Agg backend).
  - Captures stdout and stderr.
  - Formats the last expression like IPython: `_repr_html_` for DataFrames, `repr` otherwise.
  - Captures matplotlib figures as PNG.
- **`runtime/RuntimeContext`:**
  - One worker per page, with a **shared namespace per lesson**, so cells build on each other like a notebook.
  - "Restart" and "Run all above".
  - A per-cell time limit (10 s default, configurable); Stop terminates the worker.
- **`<CodeCell>` component:**
  - Editable CodeMirror editor: **Run**, **Reset to original**, **Copy**, and a status line (running, duration, error).
  - Outputs rendered with the existing safe renderers.
  - Keyboard: Ctrl/Cmd+Enter runs; Shift+Enter runs and moves to the next cell.
  - Edits persist per user per cell in `localStorage`, with a "Reset" to discard.
- **Dataset mounting:** a cell or lesson declares `datasets: [tips]`, and the runtime fetches the files into the virtual filesystem at the **same paths** the notebook snippets use. Code then behaves identically on the page and in Open in Notebook.

**Infrastructure:**
- CI downloads the pinned Pyodide (checksum-verified) into the release artifact.
- The edge serves `/pyodide/` and `/datasets/` with `Cache-Control: public, max-age=31536000, immutable` and the correct `application/wasm` type.
- Bundle budget: the main bundle stays under 120 KB gzipped; editor and runtime are split into lazy chunks.

**Backend:** none in this stage (the runtime is client-only). A lightweight `POST /learning/events` arrives in Stage 2.

*Exit:* any page can render `<CodeCell>` and run pandas code with a dataset in under 1 s after warm-up. Unit tests cover the worker protocol (with a mock), and an e2e smoke test runs a cell.

### Stage 2: Interactive Learn stages (Inspect, Execute, Debug, Practice) with a slide experience
**Content schema v2** (backwards-compatible; validated by `validate_content.py`). Existing lessons keep working.

| Block | Change |
|---|---|
| `code` | **Runnable by default** in the inspect and execute stages; new fields `runnable`, `setup` (hidden code run first), `datasets`, `expected` (optional output to compare against) |
| `exercise` (new) | Prompt, starter code, hidden `checks` (`python_assertions`, same format as the grader), hints, optional solution reveal after N attempts |
| `debug` (new) | Broken code, the error the learner should observe, `checks` that pass once it's fixed, hints, and a "show the fix" step |
| `quiz` (new) | Short multiple-choice check of understanding (pure frontend) |
| `book_ref` (new) | "Read more: *Python for Data Analysis*, §5.2 Essential Functionality, p.136" |

**Stage UX:**
- Stages become **full-width slides**: ←/→ keys, swipe on mobile, a progress dots bar, "Run all cells in this slide".
- The existing tabs stay as a jump menu.
- **Inspect / Execute:** every code block is an editable, runnable `<CodeCell>`; the authored output shows as "expected" until the learner runs it.
- **Debug:** a `debug` block runs the broken code to show the real traceback, then **Check fix** runs the checks client-side.
- **Practice:** an `exercise` block gives an in-page editor with **Run** and **Check**; **Open full exercise** links to the Practice sandbox.
- **"Open in Notebook" is unchanged** (same button, same API).

**Progress signals:**
- New `learning_events` table (`user_id, lesson_id, stage, block_id, kind[view|run|check_pass|check_fail|hint], created_at`, index `(user_id, created_at)`).
- Batched writes (every 10 s or on navigation) to `POST /learning/events`, rate-limited.
- These feed the Stage 5 dashboard, and `LessonProgress` moves to `completed` when all practice checks pass.

*Exit:* every existing lesson's inspect and execute code runs on the page. Debug and practice blocks validate client-side. Content validation and new component tests pass.

### Stage 3: Book-based curriculum (the largest stage, delivered in waves)
**Approach (see D1 for the licensing decision):**
- Follow the book's **chapter and section structure and its examples**, with **original explanations** written for independent learners.
- Each lesson links to the exact book section and page.
- Code examples are **adapted from the book**. O'Reilly's "Using Code Examples" allows using example code in programs and documentation without permission, unless a *significant portion* is reproduced. Each snippet is attributed, and the corpus stays well below that threshold.
- No book prose, figures or the PDF itself are reproduced.

**Modernisation:** the book targets pandas 0.21 (2017). Every snippet is updated for current pandas and NumPy: removed APIs such as `.ix`, `pd.rolling_*` and `pd.TimeGrouper`; changed defaults; `Categorical` changes. Each change is noted with a "Book vs today" callout so learners reading the book aren't confused.

**Datasets:**
- **Import into the dataset pipeline** (manifest, checksum, licence fields) the book's companion files from `wesm/pydata-book` (2nd-edition branch): `examples/*` (`ex1.csv`… used throughout chapters 6–8), babynames, bitly_usagov, fec, usda_food, mta_perf and haiti.
- **MovieLens 1M** has GroupLens redistribution terms, so the fetch script downloads it from the source at build time rather than us redistributing it.
- Licence status is recorded per dataset (the manifest already has fields for this).

**New path "Data Analysis with Python (book track)" mapped to chapters:**

| Wave | Book chapters | Modules / lessons (approx.) | Practice |
|---|---|---|---|
| A: Foundations | 2 Python, IPython and Jupyter · 3 Built-in data structures, functions, files · 4 NumPy basics (ndarray, ufuncs, array-oriented programming, random walks) | 3 modules, ~9 lessons | ~10 exercises (e.g. random-walk statistics, vectorised array ops) |
| B: pandas core | 5 Getting started with pandas · 6 Data loading and file formats · 7 Data cleaning and preparation | 3 modules, ~10 lessons | ~12 (ex1–ex7 CSV parsing, missing data, string cleaning) |
| C: Wrangling and aggregation | 8 Join, combine, reshape · 10 GroupBy, pivot tables, crosstab | 2 modules, ~8 lessons | ~10 (merges, pivots, tips groupby) |
| D: Visualisation and time | 9 Plotting (matplotlib, pandas, seaborn) · 11 Time series | 2 modules, ~9 lessons | ~8 (resampling, rolling windows) |
| E: Advanced and modelling | 12 Advanced pandas (categoricals, method chaining) · 13 Modelling libraries (patsy, statsmodels, scikit-learn) | 2 modules, ~6 lessons | ~6 |
| F: Capstones | 14 Data analysis examples: Bitly, MovieLens, baby names, USDA food, FEC | 1 module, 5 capstone lessons | 5 multi-step projects |
| G (optional): Appendix A | Advanced NumPy | 1 module | 3 |

**The current curriculum** is kept as an elective "Machine learning track" (trees, XGBoost, model evaluation go beyond the book), unless D5 decides otherwise. Existing lesson progress is preserved.

**Authoring pipeline:**
1. Extract the book outline (sections and page numbers) with `pdftotext` into a *private, git-ignored* working file, used only as a syllabus map.
2. Draft each lesson's 7 stages to schema v2, with runnable cells, debug blocks drawn from the common mistakes in that section, and exercises built on the book's examples.
3. **Executable verification:** a CI job runs every runnable cell and every exercise's starter+solution and checks, in **both** the notebook environment and headless Pyodide. It fails on errors or output divergence.
4. A human review checklist per lesson: accuracy, original wording, attribution, difficulty progression.

*Exit per wave:* lessons and exercises are live, CI content execution is green, and wave datasets are in the catalogue.

### Stage 4: Practice sandbox (LeetCode/GfG-style)
**Layout:** a three-panel page.
- **Problem panel:** description, examples, constraints, dataset preview, hints, book reference.
- **Editor:** CodeMirror; starter code; Reset; saved drafts.
- **Console and tests:** Run (your code), **Run tests** (visible sample checks, in the browser), **Submit**.

**Submission:**
- **Submit** is authoritative and runs server-side. A new `POST /practice/exercises/{slug}/submissions {source}` sends the code to the existing grader (local sandbox: same `grade_runner`, same `python_assertions`, timeouts, rate limit). It records a `PracticeAttempt` with `mode = sandbox` and stores the source snapshot.
- Hidden tests never reach the browser. Only sample tests are shipped for in-browser runs.
- **API change needed:** exercise detail (`practice/service.py:131-153`) today returns neither the starter code nor any tests. Extend it to return `starter_code` (flattened from `starter_notebook`) and the `sample` tests only. Exercise YAML gains a `sample: true` flag per test; hidden tests stay server-only.
- Results show per test (✓/✕, message, runtime). There's a submissions history and an "Accepted" badge.

**Other features:**
- **"Open in notebook" for exercises stays** as an alternative mode (unchanged behaviour).
- **Practice list:** filters by book chapter, difficulty and status (solved, attempted, new); acceptance rate per problem.

*Exit:* every exercise is solvable fully on the page. Server results match notebook-mode results (parity tests).

### Stage 5: Student Progress, an interactive dashboard
**Backend:** `GET /analytics/me/learning?from&to&course_id` aggregates `LessonProgress`, `learning_events`, `PracticeAttempt` and the existing grading data, with indexed queries:
- an activity calendar (counts per day);
- a current and longest streak;
- completion per module and chapter;
- practice solved, attempted and acceptance rate per topic;
- time spent per week;
- assignment score trend and rubric mastery (existing);
- suggested next lesson and weakest topics.

**UI** (Recharts, lazy-loaded):
- KPI cards: lessons completed, problems solved, streak, average score.
- **Activity heatmap calendar** (click a day to see what you did).
- **Book progress:** radial or segmented progress per chapter (click to jump to the next lesson).
- **Practice by topic:** stacked bar of solved vs attempted (click to filter the practice list).
- **Score trend line** with tooltips and due-date markers.
- **Rubric mastery radar.**
- **Time-on-task area chart.**
- Date-range and course filters; empty states that point to the first lesson.

*Exit:* the dashboard renders for new and active users, and drill-downs navigate correctly. Accessibility: charts have table fallbacks and keyboard focus.

### Stage 6: Teacher tools

**6a. Run and verify a submission:**
- **"Open in my workspace"** (recommended primary action). New `POST /submissions/{id}/open-copy` copies the immutable snapshot into the **teacher's own notebook workspace** (teacher's shard). It's idempotent per submission version and named `<student>-<assignment>-attempt<N>.ipynb`, with the kernel ready. It opens JupyterLab in a new tab to run every cell. This reuses the proven "Copy to my notebooks" mechanism. Staff only, logged, and the student's original is never modified.
- **"Run in browser"** (quick check). A side panel loads the snapshot's code cells into the Pyodide runtime with the assignment's datasets mounted; **Run all**, compare outputs.
- **Download .ipynb** stays.

**6b. Rubric and total marks while posting:**
- The assignment **create** form embeds the rubric builder: add, remove and reorder criteria, points per criterion, descriptions.
- **Total marks** is either *derived* (sum of criteria) or *set explicitly*, with validation that they match, or an option to scale.
- Presets: "Single overall score", "Analysis / Code quality / Explanation", plus "Copy from a previous assignment".
- **API:** `AssignmentCreate` accepts optional `rubric{title, criteria[]}`, created in the **same transaction**; the default single criterion is used only if omitted.
- **Edit page:** full control until the first submission. After that, labels and points stay editable but criteria can't be added or removed (protects grade history). The UI explains this and offers "Duplicate assignment with a new rubric".

**6c. Interactive Insights:**
- **Backend:** extend `GET /analytics/courses/{id}` with a submissions timeline relative to the due date, a score histogram per assignment (bins), criterion averages per assignment, and per-student practice and lesson completion for the class.
- **UI (Recharts):**
  - a **score distribution** histogram (pick an assignment, click a bin to see those students);
  - a **completion funnel** (assigned → submitted → graded → returned);
  - **submissions over time** with a due-date line (late submissions highlighted);
  - **criterion mastery** bars or radar (click to see the weakest students for that criterion);
  - a **student scatter** (average score vs. lesson completion, click to open the student);
  - **book-track progress of the class** (heatmap of students × chapters).
- Filters by assignment, date range and topic; CSV export stays.

*Exit:* a teacher can open and run any submission in one click; post an assignment with a custom rubric and total; and explore Insights with drill-downs.

### Stage 7: Hardening and release
- **Performance:** route-level code splitting (editor, runtime, charts). Lighthouse targets: Learn page interactive under 2.5 s on campus Wi-Fi; Pyodide warm start under 1 s after cache.
- **Tests:**
  - backend: events, sandbox submissions, open-copy, rubric-on-create, analytics; plus permission-matrix rows;
  - frontend: CodeCell, worker protocol, dashboards;
  - Playwright e2e for one lesson, one practice problem and one grading flow;
  - the CI content-execution job.
- **Observability:** metrics for sandbox submissions, grader queue and latency, and learning events per minute; dashboard panels; alert on grader backlog.
- **Docs:** ADR-012 (in-browser execution and book track), the content authoring guide, an updated API.md, and an update to `submission/PROJECT_GUIDE.md`.
- **Deploy:**
  1. Additive migrations (`learning_events`, practice `mode`/`source`).
  2. Pyodide and datasets in the release artifact.
  3. Approval-gated pipeline with automatic rollback.

---

## 3. Recommended order and effort

| Order | Stage | Size | Depends on |
|---|---|---|---|
| 1 | 0: Fixes and hygiene | S (½–1 day) | — |
| 2 | 1: Runtime foundation | M (3–4 days) | 0 |
| 3 | 6a + 6b: Run submission, rubric on create | M (2–3 days) | 1 (for "Run in browser"); open-copy and rubric are independent |
| 4 | 2: Interactive Learn stages | M–L (4–5 days) | 1 |
| 5 | 3: Book curriculum, waves A→F | **XL** (~2–3 days per wave for authoring and verification) | 2 (schema v2); waves can run in parallel with 4–6 |
| 6 | 4: Practice sandbox | M–L (4 days) | 1, grader |
| 7 | 5: Student dashboard | M (3 days) | 2 (events), 4 (attempts) |
| 8 | 6c: Teacher Insights | M (2–3 days) | 5's chart foundation |
| 9 | 7: Hardening and release | M (2–3 days) | all |

Quick wins land first:
- Stage 0 fixes the empty datasets.
- Stage 6b gives teachers rubric control.

The book track is authored in waves alongside the platform work, so learners see value early.

---

## 4. Decisions needed before implementation

| # | Decision | Recommendation |
|---|---|---|
| D1 | How to use the book | Follow its structure and examples, with **original explanations** and per-section references; adapt code snippets with attribution; **don't** reproduce prose or figures, and keep the PDF out of the repo and off the servers. (The 3rd edition is free to read online; links can point there for learners without the book.) |
| D2 | Where on-page code runs | **In the browser (Pyodide)**; the server only for authoritative practice submissions and full notebooks |
| D3 | Code editor | **CodeMirror 6** (light) rather than Monaco (heavy) |
| D4 | Chart library for dashboards | **Recharts**, lazy-loaded; keep `Chart.tsx` for lesson charts |
| D5 | Existing ML lessons not in the book | Keep as an elective "Machine learning track" |
| D6 | Practice grading | Sample tests in the browser for instant feedback; **Submit** graded server-side with hidden tests |
| D7 | Teacher "run submission" | **Open a copy in the teacher's workspace** (real kernel) + "Run in browser" quick check |
| D8 | Book datasets | Import the companion example files and public-domain datasets; fetch MovieLens from GroupLens at build time |
| D9 | Learner code persistence | Browser `localStorage` for drafts; the server stores only practice submissions |

---

## 5. Risks

| Risk | Mitigation |
|---|---|
| Book code is from 2017 and some APIs no longer exist | Modernise every snippet; "Book vs today" callouts; CI executes all content |
| Pyodide download size on slow networks | Self-hosted, immutable cache, lazy loading, progress UI; notebook mode remains as a fallback |
| Divergence between Pyodide and CPython | Dual-runtime CI execution; limit content to supported packages |
| Copyright | D1 approach; attribution; no prose or PDF reproduction; licence fields per dataset |
| Grader load from sandbox submissions on 1-CPU API nodes | Rate limits; concurrency 1 per node; monitor queue latency; move grading to a dedicated node if needed |
| Content authoring volume (≈50 lessons, ≈55 exercises) | Waves; executable verification; review checklist |
