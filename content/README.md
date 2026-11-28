# Curriculum content

Authored teaching content, validated in CI and loaded into the database by
`scripts/seed.py`.

```
content/
├── paths.json        the learning path → module ordering
├── lessons/          one YAML file per module, containing its lessons
└── exercises/        one YAML file per exercise
```

## Lesson structure

Every lesson must contain the **seven stages**, each an ordered list of blocks:

| Stage | Purpose |
|---|---|
| `explore` | Meet the data or the problem |
| `understand` | Explain the concept, no unexplained jumps |
| `inspect` | Look at the actual values/shape |
| `execute` | Run code and see output |
| `visualize` | See the result as a chart |
| `debug` | Common errors and how to fix them |
| `practice` | Checklist and pointer to the exercise |

`scripts/validate_content.py` enforces this; a missing stage fails CI.

### Block types

`markdown`, `code`, `output`, `table`, `chart`, `callout`, `steps`,
`mistakes`, `checklist`, `dataset`, `glossary`, and the interactive schema-v2
blocks `exercise`, `debug`, `quiz` and `book_ref` (ADR-012).

Charts declare their data inline under `spec` (`type`: scatter, bar, line,
histogram or box; `x`, `y`, `series`, `bins`, `data`). The frontend renders
them as SVG.

### Interactive code (schema v2)

- **`code`** blocks are editable and run in the learner's browser (Pyodide).
  - Cells in a lesson share one namespace.
  - Optional fields: `setup` (hidden code run first), `datasets`, `expected`,
    `timeout_seconds` (default 10, max 120), and `runnable: false` for code
    needing seaborn, lxml, pyarrow, openpyxl, xgboost or the network.
  - A text `output` block right after a code block is shown as **Expected
    output** and is compared with what the code prints.
- **`exercise`** fields: `id`, `prompt`, `setup`, `starter`, `checks`
  (`[{id, description, code}]` assertions, same format as the grader),
  `hints`, `solution`.
- **`debug`** fields: `id`, `prompt`, `setup`, broken `code`, `error`,
  `checks`, `hints`, `fix`, `explanation`.
- **`quiz`** fields: `id`, `question`, `options: [{text, correct?, explain}]`.
- **`book_ref`** fields: `chapter`, `section`, `title`, `page`, `url`.

Exercise and debug blocks run in a fresh namespace, so give them a complete
`setup`. When every exercise/debug block in a lesson passes, the lesson is
marked complete.

Practice exercise files mark one easy test `sample: true`. Sample tests run in
the browser ("Run tests"). The rest are hidden and only run on **Submit**,
which grades on the server. Provide `solution_code` so CI can prove the
exercise is solvable.

### Verifying content

```
python scripts/validate_content.py                    # structure
python scripts/fix_yaml_blocks.py content/lessons/*.yaml
<notebook-stack python> scripts/verify_content.py      # runs every cell (CPython)
<notebook-stack python> scripts/verify_content.py --dump /tmp/l.json \
  && node scripts/verify_content_pyodide.mjs /tmp/l.json   # same, in Pyodide
```

`--update-expected` rewrites stale `output` blocks from what the code prints.

### Book track

`book-*` modules follow *Python for Data Analysis* (2nd ed.):

- Prose is original. Code is adapted from the book and attributed with
  `book_ref`.
- Code is modernised for pandas 3 / NumPy 2, with "Book vs today" callouts
  where the API changed.
- The book PDF must never be committed or served.

A lesson may also carry a `notebook_activity` with `cells`, which becomes the
notebook the student opens from **Open in Notebook**.

## Exercise structure

```yaml
slug: pandas-select-iris
title: Select and Derive in Iris
topic: Pandas
difficulty: Medium          # Easy | Medium | Hard
estimated_minutes: 18
datasets: [iris]
related_lesson: pandas-series-and-dataframes
objective: ...
instructions:
  markdown: |
    ...
starter_notebook:
  intro_markdown: |
    ...
  cells:
    - source: |
        import pandas as pd
        df = pd.read_csv("/opt/opencs/datasets/iris/v1/iris.csv")
hints:
  - "..."
evaluation:
  type: python_assertions
  timeout_seconds: 60
  tests:
    - id: filtered-frame
      description: ...
      code: |
        assert long is not None
```

### Evaluation rules

- `tests[].code` runs after all notebook cells, in the same namespace, inside
  the grading sandbox — never in the API process.
- `solution_code` is **never serialised** through the API. The validator warns
  if it is present so it stays server-side only.
- `timeout_seconds` bounds each test.
- An exercise without `tests` is instructor-assessed; the API returns
  `409 NO_AUTOMATED_CHECKS` if a student requests evaluation.

## Rules

1. No unexplained jumps — assume the previous lesson was read.
2. Every lesson ends with something the student can run.
3. Dataset paths in code use `/opt/opencs/datasets/...` (the read-only mount).
4. Content is versioned in git; the database is reseeded from it.

## Validate

```bash
make validate     # or: python scripts/validate_content.py
```
