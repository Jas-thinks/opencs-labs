# ADR-013 — Automatic grading of `.ipynb` submissions

Status: Accepted (implementation in `feature/autograder`)
Related: ADR-009, ADR-010, ADR-011, ADR-012

## Context

Teachers need every turned-in notebook graded against the assignment rubric,
whether it was produced in the OpenCS workspace, uploaded, or written in Colab
or a local Jupyter. The existing practice grader (`grade_runner.py`) is
synchronous, fails every check if one cell raises, and runs checks in the
student's namespace. It is the wrong tool for grading coursework in bulk.

## Decisions

- **D1** Checks are generated from a solution notebook into an editable list;
  Python asserts are an advanced option.
- **D2** Per assignment: `off` (default), `review` (auto result is a staff-only
  draft), `auto_release` (only with full automatic coverage).
- **D3** Auto grades are written by a system user (`autograder@opencs.local`,
  `role=system`, inactive, no password) with `submission_grades.source`.
- **D4** "Check my work" is deferred; the API returns `TRY_NOT_AVAILABLE`.
- **D5** Grading runs only on `ctl` in the 12-node cluster. APIs never execute
  student code.
- **D6** Execution is top-to-bottom, continues after errors, and snapshots
  answers at the end of each section. Stored outputs are never trusted.
- **D7** Late penalties are applied in auto-release; review mode shows the hint.
- **D8** Demo submissions use dedicated `demo.*` accounts; `--include-enrolled`
  is explicit.
- **D9** Re-grading never changes released grades silently.
- **D10** Every attempt is graded; re-runs target the latest attempt.
- **D11** A run uses the active verified spec at start.
- **D12** Normalisation uses IPython's transformer when present and a line-based
  fallback otherwise.

## Runner v2

`notebook-image/autograde/` is a judge process and a student subprocess that
exchange JSON lines. Only JSON, Arrow IPC and `.npy` (no pickle) cross the
boundary. `notebook-image/grade_runner.py` is unchanged, so the practice grader
contract is untouched.

## Sandbox and residual risk

The lab containers have no Docker and no systemd, and unprivileged user
namespaces are not guaranteed. The default on the cluster is therefore
`rlimit`: `RLIMIT_AS` (192 MiB), CPU, file-size and descriptor limits, a scrubbed
environment, and a process-group kill on timeout. The student process runs as
the same OS user as the worker, so a determined student could read files that
user can read (`worker.env`). Accepted because grading runs only on `ctl`, the
cluster is a development deployment, and a Docker/Kubernetes sandbox remains
available where those runtimes exist. `bwrap` is used automatically when it is
available.

## Memory

Each container is capped at 1 CPU / 512 MiB. At the time of writing, `ctl` uses
about 170 MiB anonymous memory for the worker, edge, watchdog and agent, so the
student process is capped at 192 MiB and the pool runs one job at a time. Peak
RSS is recorded by every run and should be watched.

## Consequences

- Submit latency is one extra INSERT + job row.
- Grading is asynchronous through the existing outbox, with a dedicated worker
  pool so long runs cannot starve notifications.
- The runner reports outcomes only; points are computed in the backend, so
  scoring changes never require an image rebuild.
