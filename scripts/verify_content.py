#!/usr/bin/env python3
"""Execute lesson and exercise content so broken examples never ship.

For every lesson (in path order):
  * runnable ``code`` blocks run top to bottom in one namespace (like the page);
  * ``exercise`` blocks: setup + starter must run without a SyntaxError, and
    setup + solution must pass every check;
  * ``debug`` blocks: setup + broken code must fail (raise the declared error,
    or fail a check), and setup + fix must pass every check;
  * text ``output`` blocks that follow a code block are compared with what the
    code printed (whitespace-normalised) and reported as warnings if different.
For every exercise file with ``solution_code``: starter cells + solution must
pass all tests.

Datasets are read from datasets/serving (the container mount path in content
is rewritten), matplotlib uses Agg, each snippet has a time limit.

Usage:
    python scripts/verify_content.py [--lesson SLUG ...] [--module SLUG] [--strict-output]
Exit status is non-zero on any error.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import re
import signal
import sys
import time
import traceback
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
CONTENT = REPO / "content"
MOUNT = "/opt/opencs/datasets"
SERVING = str(REPO / "datasets" / "serving")
TIME_LIMIT = int(os.environ.get("VERIFY_TIME_LIMIT", "90"))

os.environ.setdefault("MPLBACKEND", "Agg")
import warnings  # noqa: E402

# plt.show() under Agg warns "FigureCanvasAgg is non-interactive"; the browser
# runtime suppresses the same warning, so it must not count as printed output.
warnings.filterwarnings("ignore", message=".*non-interactive.*")


DUMPED: list[dict] = []

# (lesson slug, old expected text, new printed text) collected by --update-expected
UPDATE_EXPECTED: list[tuple[str, str, str]] | None = None


def rewrite_expected(updates: list[tuple[str, str, str]]) -> int:
    """Replace authored ``output`` block text with what the code prints today.

    Edits the YAML text in place (keeps comments/formatting): finds the
    literal block whose content equals the old text and re-indents the new one.
    """
    changed = 0
    files = sorted((CONTENT / "lessons").glob("*.yaml"))
    for _slug, old, new in updates:
        old_lines = old.rstrip("\n").split("\n")
        for path in files:
            lines = path.read_text().split("\n")
            for i, line in enumerate(lines):
                if line.strip() != "text: |":
                    continue
                indent = len(line) - len(line.lstrip()) + 2
                body = lines[i + 1 : i + 1 + len(old_lines)]
                if [b[indent:] if b.strip() else "" for b in body] == old_lines:
                    new_lines = new.rstrip("\n").split("\n")
                    new_body = [(" " * indent + n) if n else "" for n in new_lines]
                    lines[i + 1 : i + 1 + len(old_lines)] = new_body
                    # Leading spaces on the first line need an explicit indentation indicator.
                    lines[i] = line.rstrip() + ("2" if new_lines[0][:1] == " " else "")
                    path.write_text("\n".join(lines))
                    changed += 1
                    break
            else:
                continue
            break
    return changed


class Timeout(BaseException):
    pass


def _alarm(signum, frame):  # noqa: ARG001
    raise Timeout(f"exceeded {TIME_LIMIT}s")


def localise(code: str) -> str:
    return code.replace(MOUNT, SERVING)


HAS_ALARM = hasattr(signal, "SIGALRM") and hasattr(signal, "alarm")  # not in Pyodide (scripts/verify_content_pyodide.mjs)


def run(code: str, ns: dict, label: str) -> tuple[str, BaseException | None]:
    out = io.StringIO()
    if HAS_ALARM:
        signal.signal(signal.SIGALRM, _alarm)
        signal.alarm(TIME_LIMIT)
    error: BaseException | None = None
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            tree = compile(localise(code), label, "exec")
            exec(tree, ns)  # noqa: S102 - trusted, repository content
    except BaseException as exc:  # noqa: BLE001
        error = exc
    finally:
        if HAS_ALARM:
            signal.alarm(0)
        try:
            import matplotlib.pyplot as plt

            plt.close("all")
        except Exception:  # noqa: BLE001
            pass
    return out.getvalue(), error


def check_all(code: str, checks: list[dict], label: str) -> tuple[list[str], BaseException | None]:
    ns: dict = {"__name__": "__main__"}
    _, error = run(code, ns, label)
    if error is not None:
        return [f"code raised {type(error).__name__}: {error}"], error
    failures = []
    for check in checks:
        _, err = run(check["code"], ns, f"{label}:check:{check['id']}")
        if err is not None:
            failures.append(f"check '{check['id']}' failed: {type(err).__name__}: {err}")
    return failures, None


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.counts = {"cells": 0, "exercises": 0, "debug": 0, "exercise_files": 0}

    def error(self, msg: str) -> None:
        self.errors.append(msg)
        print(f"ERROR {msg}")

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)
        print(f"WARN  {msg}")


def verify_lesson(lesson: dict, report: Report, strict_output: bool) -> None:
    slug = lesson["slug"]
    ns: dict = {"__name__": "__main__"}
    setups_done: set[str] = set()
    for stage in lesson.get("content", {}).get("stages", []):
        blocks = stage.get("blocks", [])
        for index, block in enumerate(blocks):
            where = f"{slug}/{stage.get('key')}#{index}"
            btype = block.get("type")
            if btype == "code" and block.get("runnable", True) and block.get("language", "python") == "python":
                setup = block.get("setup")
                if setup and setup not in setups_done:
                    _, err = run(setup, ns, f"{where}:setup")
                    if err:
                        report.error(f"{where}: setup raised {type(err).__name__}: {err}")
                    setups_done.add(setup)
                printed, err = run(block["source"], ns, where)
                report.counts["cells"] += 1
                if err is not None:
                    tb = "".join(traceback.format_exception_only(type(err), err)).strip()
                    report.error(f"{where}: {tb}")
                    continue
                expected = block.get("expected")
                nxt = blocks[index + 1] if index + 1 < len(blocks) else None
                if expected is None and nxt and nxt.get("type") == "output" and nxt.get("kind") == "text":
                    expected = nxt.get("text")
                if expected is not None and printed.strip() and norm(printed) != norm(expected):
                    if UPDATE_EXPECTED is not None and block.get("expected") is None:
                        UPDATE_EXPECTED.append((slug, expected, printed))
                        continue
                    msg = f"{where}: printed output differs from expected\n    got:      {norm(printed)[:160]}\n    expected: {norm(expected)[:160]}"
                    (report.error if strict_output else report.warn)(msg)
            elif btype == "exercise":
                report.counts["exercises"] += 1
                setup = block.get("setup") or ""
                starter = f"{setup}\n\n{block.get('starter', '')}"
                try:
                    compile(localise(starter), where, "exec")
                except SyntaxError as exc:
                    report.error(f"{where}: starter is not valid Python: {exc}")
                if not block.get("solution"):
                    report.error(f"{where}: exercise without solution cannot be verified")
                    continue
                failures, _ = check_all(f"{setup}\n\n{block['solution']}", block["checks"], where)
                for failure in failures:
                    report.error(f"{where}: solution: {failure}")
                starter_failures, _ = check_all(starter, block["checks"], where)
                if not starter_failures:
                    report.warn(f"{where}: the starter already passes every check")
            elif btype == "debug":
                report.counts["debug"] += 1
                setup = block.get("setup") or ""
                failures, err = check_all(f"{setup}\n\n{block['code']}", block["checks"], where)
                if not failures:
                    report.error(f"{where}: the broken code passes every check")
                declared = block.get("error")
                if declared and (err is None or type(err).__name__ != declared):
                    got = type(err).__name__ if err else "no exception"
                    report.error(f"{where}: broken code should raise {declared}, got {got}")
                if not block.get("fix"):
                    report.error(f"{where}: debug block without fix cannot be verified")
                    continue
                fixed, _ = check_all(f"{setup}\n\n{block['fix']}", block["checks"], where)
                for failure in fixed:
                    report.error(f"{where}: fix: {failure}")


def verify_exercise_file(path: Path, report: Report) -> None:
    import yaml

    spec = yaml.safe_load(path.read_text())
    solution = spec.get("solution_code")
    tests = (spec.get("evaluation") or {}).get("tests") or []
    if not solution or not tests:
        return
    report.counts["exercise_files"] += 1
    cells = spec.get("starter_notebook", {}).get("cells", [])
    first = ""
    for cell in cells:  # data-loading cell(s): every code cell before the first TODO
        source = cell if isinstance(cell, str) else cell.get("source", "")
        if (isinstance(cell, dict) and cell.get("cell_type") == "markdown") or "TODO" in source:
            break
        first += source + "\n"
    failures, _ = check_all(f"{first}\n{solution}", tests, path.name)
    for failure in failures:
        report.error(f"{path.name}: solution_code: {failure}")


def main() -> int:
    import yaml

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--lesson", action="append", default=[])
    parser.add_argument("--module", action="append", default=[])
    parser.add_argument("--file", action="append", default=[], help="verify module YAML files directly (not via paths.json)")
    parser.add_argument("--exercise", action="append", default=[], help="verify exercise YAML files' solution_code")
    parser.add_argument("--strict-output", action="store_true")
    parser.add_argument("--skip-exercises", action="store_true")
    parser.add_argument("--update-expected", action="store_true", help="rewrite stale output blocks")
    parser.add_argument("--dump", metavar="JSON", help="write the selected lessons as JSON and exit (for the Pyodide run)")
    args = parser.parse_args()
    global UPDATE_EXPECTED
    if args.update_expected:
        UPDATE_EXPECTED = []
    report = Report()
    started = time.time()
    paths = yaml.safe_load((CONTENT / "paths.json").read_text())
    if args.file or args.exercise:
        for file in args.file:
            module = yaml.safe_load(Path(file).read_text())
            for lesson in module.get("lessons", []):
                if args.lesson and lesson["slug"] not in args.lesson:
                    continue
                if args.dump:
                    DUMPED.append(lesson)
                else:
                    verify_lesson(lesson, report, args.strict_output)
        for file in args.exercise:
            verify_exercise_file(Path(file), report)
        paths = {"paths": []}
    for path in paths["paths"]:
        for module_slug in path["modules"]:
            if args.module and module_slug not in args.module:
                continue
            module = yaml.safe_load((CONTENT / "lessons" / f"{module_slug}.yaml").read_text())
            for lesson in module.get("lessons", []):
                if args.lesson and lesson["slug"] not in args.lesson:
                    continue
                if args.dump:
                    DUMPED.append(lesson)
                else:
                    verify_lesson(lesson, report, args.strict_output)
    if args.dump:
        import json

        Path(args.dump).write_text(json.dumps(DUMPED))
        print(f"wrote {len(DUMPED)} lessons to {args.dump}")
        return 0
    if not args.skip_exercises and not args.lesson and not args.module and not args.file and not args.exercise:
        for path in sorted((CONTENT / "exercises").glob("*.yaml")):
            verify_exercise_file(path, report)
    if UPDATE_EXPECTED:
        print(f"updated {rewrite_expected(UPDATE_EXPECTED)} of {len(UPDATE_EXPECTED)} stale output blocks")
    c = report.counts
    print(
        f"\nverified {c['cells']} cells, {c['exercises']} exercise blocks, {c['debug']} debug blocks, "
        f"{c['exercise_files']} exercise solutions in {time.time() - started:.0f}s: "
        f"{len(report.errors)} errors, {len(report.warnings)} warnings"
    )
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
