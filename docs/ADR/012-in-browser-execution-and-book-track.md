# ADR-012: In-browser Python execution and the book-based curriculum

- **Status:** accepted (2026-11-28)
- **Supersedes:** nothing; extends ADR-009 (manual grading) and ADR-011 (CI/CD)
- **Plan:** `docs/IMPLEMENTATION_PLAN_INTERACTIVE_LEARNING.md` (decisions D1–D9)

## Context

Learners wanted editable, runnable code on every lesson page (as on GfG or
LeetCode), a practice sandbox, and a curriculum that follows *Python for Data
Analysis* (McKinney, 2nd ed.). The cluster has 1 CPU and 512 MiB per container
and 8 notebook slots, so one server kernel per page or cell is not affordable.

## Decision

1. **Pyodide in a Web Worker** runs all on-page code (Learn cells, exercise
   and debug checks, practice "Run tests", teacher "Run in browser").
   - Pinned to Pyodide 314.0.8 and self-hosted under `/pyodide/`
     (`scripts/fetch_pyodide.py`, sha256-verified, `immutable` caching).
   - One worker per page; each lesson has its own namespace. A run that exceeds
     its time limit (10 s by default, per-block `timeout_seconds`) or is
     stopped terminates the worker.
   - Datasets are fetched from `/dataset-files/<slug>/v<N>/…` into the worker's file
     system at the notebook mount path (`/opt/opencs/datasets/…`), so the same
     code runs on the page, in Open in Notebook and in the grader.
   - Output uses the nbformat shape and the existing sandboxed renderers.
2. **The server stays authoritative.** Practice *Submit*
   (`POST /practice/exercises/{slug}/submissions`) uses the existing grader
   with every test. Only tests flagged `sample` reach the browser. Teachers can
   open a copy of a submission in their own JupyterLab
   (`POST /submissions/{id}/open-copy`).
3. **Editor: CodeMirror 6; charts: Recharts.** Both are lazy-loaded chunks, and
   the main bundle stays under 120 KB gzipped.
4. **Content schema v2** adds runnable `code` (`setup`, `datasets`, `expected`,
   `timeout_seconds`, `runnable`) and the `exercise`, `debug`, `quiz` and
   `book_ref` blocks. "Open in Notebook" is unchanged.
5. **Dual-runtime content CI.** `scripts/verify_content.py` executes every
   runnable cell, exercise solution and debug fix in CPython, using the
   notebook image pins. `scripts/verify_content_pyodide.mjs` runs the same
   checks inside Pyodide. A broken example cannot ship.
6. **Book track (D1).**
   - Lessons follow the book's chapter and section structure and its examples,
     with original prose. Code is adapted and attributed per lesson via
     `book_ref`.
   - Snippets are modernised for pandas 3 / NumPy 2, with "Book vs today"
     callouts where the API changed.
   - The PDF is git-ignored and never served.
   - The existing curriculum remains as an elective machine-learning track.
7. **Book datasets** (`scripts/fetch_book_datasets.py`):
   - From the companion repository: companion files, Bitly, US baby names,
     USDA and an FEC 2012 sample.
   - MovieLens 1M is fetched from GroupLens at build time.
   - Each dataset records its licence status in its manifest.
8. **Learning events** (`learning_events`, batched `POST /learning/events`)
   feed the learner dashboard and class insights. They are analytics only,
   never grades.

## Consequences

- **Costs.**
  - The first lesson visit downloads roughly 15 MB (cached forever afterwards).
  - Pyodide lacks seaborn, lxml, pyarrow, openpyxl and xgboost, so those cells
    are marked `runnable: false` and work via Open in Notebook.
  - The release artifact grows by the Pyodide bundle (about 58 MB with
    scipy/statsmodels/sklearn) and the book datasets.
- **Unchanged.** Server load from lessons is zero. The grader is used only for
  practice *Submit* (rate-limited) and assignments.
- **Security.**
  - Learner code runs only on the learner's machine, in a worker without DOM
    access.
  - Hidden tests and solutions stay server-side.
  - Learn-stage checks are client-side by design, so they are not grades.
