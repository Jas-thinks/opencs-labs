"""Check evaluation (§7). Pure functions over the judge's collected context."""

from __future__ import annotations

import ast
import json
import os
import re

from autograde.compare import MISSING, compare, load_export


def _section(ctx, sid):
    return ctx["sections"].get(sid)


def _not_run(ctx, sid, default_reason="the notebook stopped before this section"):
    sec = _section(ctx, sid)
    if sec and sec.get("status") == "done":
        return None
    return default_reason


def _first_error(ctx, sid):
    cells = ctx["section_cells"].get(sid) or []
    for index in cells:
        status = ctx["cell_status"].get(index)
        if status in ("error", "timeout", "syntax_error"):
            cell = ctx["cell_meta"].get(index) or {}
            ename = cell.get("ename") or status
            evalue = cell.get("evalue") or ""
            return f"cell {index} was {status} ({ename}{': ' + evalue if evalue else ''})"
    return None


def _export_meta(ctx, sid, name):
    sec = _section(ctx, sid) or {}
    for item in sec.get("exports") or []:
        if item.get("name") == name:
            return item
    return None


def eval_value(check, ctx):
    sid = check.get("at") or ctx.get("default_section") or "_all"
    reason = _not_run(ctx, sid)
    if reason:
        return _out(check, "not_run", reason)
    expected = ctx["ref"]["values"].get((sid, check["name"]), MISSING)
    if expected is MISSING:
        return _out(check, "unsupported", "the solution's value is not available")
    meta = _export_meta(ctx, sid, check["name"])
    if meta is None:
        error = _first_error(ctx, sid)
        if error:
            return _out(check, "error", f"{sid}'s {error}, so `{check['name']}` was never created")
        return _out(check, "missing", f"`{check['name']}` isn't defined at the end of {sid}")
    got = load_export(ctx["out_dir"], meta)
    outcome, message, diff = compare(expected, got, check.get("compare") or {})
    if outcome == "missing":
        error = _first_error(ctx, sid)
        if error:
            return _out(check, "error", f"{sid}'s {error}, so `{check['name']}` was never created")
        return _out(check, "missing", f"`{check['name']}` isn't defined at the end of {sid}")
    return _out(check, outcome, message, diff)


def eval_section_value(check, ctx):
    sid = check.get("at") or ctx.get("default_section") or "_all"
    reason = _not_run(ctx, sid)
    if reason:
        return _out(check, "not_run", reason)
    expected = ctx["ref"]["section_values"].get(sid, MISSING)
    if expected is MISSING:
        return _out(check, "unsupported", "the solution has no value at the end of this section")
    sec = _section(ctx, sid) or {}
    meta = sec.get("last_expr")
    if not meta:
        return _out(check, "missing",
                    f"{sid} should end with an expression that shows the result")
    got = load_export(ctx["out_dir"], meta)
    outcome, message, diff = compare(expected, got, check.get("compare") or {})
    return _out(check, outcome, message, diff)


def eval_output(check, ctx):
    sid = check.get("at") or ctx.get("default_section") or "_all"
    reason = _not_run(ctx, sid)
    if reason:
        return _out(check, "not_run", reason)
    sec = _section(ctx, sid) or {}
    path = sec.get("stdout_file")
    got = ""
    if path:
        try:
            with open(os.path.join(ctx["out_dir"], path), "r", encoding="utf-8") as handle:
                got = handle.read()
        except OSError:
            got = ""
    mode = check.get("mode", "contains")
    expected = check.get("expected", "reference")
    if expected == "reference":
        expected = ctx["ref"]["outputs"].get(sid, "")
    normalize = check.get("normalize") or {}
    if normalize.get("strip_trailing_ws", True):
        got = "\n".join(line.rstrip() for line in got.splitlines())
        expected = "\n".join(line.rstrip() for line in str(expected).splitlines())
    if normalize.get("collapse_blank_lines", True):
        got = re.sub(r"\n{3,}", "\n\n", got)
        expected = re.sub(r"\n{3,}", "\n\n", str(expected))
    if normalize.get("casefold"):
        got, expected = got.casefold(), str(expected).casefold()
    if mode == "exact":
        ok = got.strip() == str(expected).strip()
        message = None if ok else "printed output differs"
        return _out(check, "passed" if ok else "failed", message)
    if mode == "contains":
        ok = str(expected) in got
        return _out(check, "passed" if ok else "failed",
                    None if ok else "the expected text was not printed")
    if mode == "regex":
        try:
            ok = re.search(str(expected), got) is not None
        except re.error as exc:
            return _out(check, "error", f"bad pattern: {exc}")
        return _out(check, "passed" if ok else "failed", None if ok else "the pattern did not match")
    if mode == "numbers":
        rtol = float(check.get("rtol", 1e-6))
        atol = float(check.get("atol", 1e-9))
        exp_nums = _numbers(expected)
        got_nums = _numbers(got)
        if len(exp_nums) != len(got_nums) and not check.get("allow_extra"):
            return _out(check, "failed", f"expected {len(exp_nums)} numbers, found {len(got_nums)}")
        for a, b in zip(exp_nums, got_nums):
            if abs(a - b) > max(atol, rtol * max(abs(a), abs(b))):
                return _out(check, "failed", f"expected {a}, got {b}")
        return _out(check, "passed", None)
    return _out(check, "error", f"unknown output mode {mode}")


def _numbers(text) -> list[float]:
    text = re.sub(r"\d{1,3}(,\d{3})+", lambda m: m.group(0).replace(",", ""), str(text))
    return [float(match) for match in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", text)]


def eval_function(check, ctx):
    sid = check.get("at") or ctx.get("default_section") or "_all"
    results = ctx["calls"].get(check["id"]) or {}
    cases = []
    for case in check.get("cases") or []:
        cases.append(case.get("id"))
    hidden = check.get("hidden") or {}
    for i in range(int(hidden.get("count", 0) or 0)):
        cases.append(f"hidden-{i + 1}")
    if not cases:
        return _out(check, "error", "this check has no cases")
    passed = 0
    first_failure = None
    for case_id in cases:
        result = results.get(case_id)
        expected = ctx["ref"]["functions"].get((check["id"], case_id), MISSING)
        if expected is MISSING:
            continue
        if result is None or result.get("status") in ("missing", "error", "timeout"):
            message = f"case {case_id}: {(result or {}).get('status', 'not run')}"
            first_failure = first_failure or message
            continue
        meta = result.get("result") or {}
        got = load_export(ctx["out_dir"], meta) if meta else MISSING
        outcome, message, _diff = compare(expected, got, check.get("compare") or {})
        if outcome == "passed":
            passed += 1
        elif first_failure is None:
            first_failure = f"case {case_id}: {message or outcome}"
    total = len(cases)
    if check.get("scoring", "all") == "proportional" and total:
        return _out(check, "passed" if passed == total else "failed",
                    None if passed == total else f"{passed}/{total} cases passed",
                    fraction=passed / total)
    ok = passed == total
    return _out(check, "passed" if ok else "failed",
                None if ok else (first_failure or f"{passed}/{total} cases passed"))


def eval_figure(check, ctx):
    sid = check.get("at") or ctx.get("default_section") or "_all"
    reason = _not_run(ctx, sid)
    if reason:
        return _out(check, "not_run", reason)
    sec = _section(ctx, sid) or {}
    path = sec.get("figures_file")
    if not path:
        return _out(check, "missing", f"No chart was drawn in {sid}")
    try:
        with open(os.path.join(ctx["out_dir"], path), "r", encoding="utf-8") as handle:
            got_figures = json.load(handle).get("figures") or []
    except (OSError, ValueError):
        got_figures = []
    expected = ctx["ref"]["figures"].get(sid) or []
    if not expected:
        return _out(check, "unsupported", "the solution draws no chart in this section")
    want_type = check.get("type", "any")
    want_series = check.get("series")
    for got in got_figures:
        for axes in got.get("axes") or []:
            if want_type not in ("any", "any_bar") and axes.get("kind") != want_type:
                continue
            if want_series is not None and axes.get("series") != want_series:
                continue
            if not _field(axes.get("title"), check.get("title")):
                continue
            if not _field(axes.get("xlabel"), check.get("xlabel")):
                continue
            if not _field(axes.get("ylabel"), check.get("ylabel")):
                continue
            if check.get("data", {}).get("match") and expected:
                ref_axes = (expected[0].get("axes") or [{}])[0]
                if not _bars_match(ref_axes.get("bars"), axes.get("bars"),
                                   float(check.get("data", {}).get("rtol", 0.02))):
                    continue
            return _out(check, "passed", None)
    return _out(check, "failed", "the chart does not match the expected one")


def _field(value, wanted):
    if wanted in (None, False):
        return True
    if wanted is True:
        return bool(value)
    try:
        return re.search(str(wanted), str(value or "")) is not None
    except re.error:
        return str(value) == str(wanted)


def _bars_match(ref, got, rtol):
    if not ref or not got:
        return not ref
    try:
        ref_map = dict(zip(ref.get("labels") or [], ref.get("heights") or []))
        got_map = dict(zip(got.get("labels") or [], got.get("heights") or []))
    except Exception:  # noqa: BLE001
        return False
    if len(ref_map) != len(got_map):
        return False
    for label, height in ref_map.items():
        if label not in got_map:
            return False
        if abs(got_map[label] - height) > max(1e-9, rtol * abs(height)):
            return False
    return True


def eval_code(check, ctx):
    sid = check.get("at") or ctx.get("default_section") or "_all"
    sources = ctx["section_sources"].get(sid)
    if sources is None:
        return _out(check, "missing", f"{sid} was not found")
    text = "\n".join(sources)
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return _out(check, "error", f"the section has a syntax error: {exc}")
    calls = set()
    imports = set()
    loops = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                calls.add(func.id)
            elif isinstance(func, ast.Attribute):
                calls.add(func.attr)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
        elif isinstance(node, (ast.For, ast.While)):
            loops += 1
    for name in check.get("must_call") or []:
        if name not in calls:
            return _out(check, "failed", f"{sid} does not call `{name}`")
    for name in check.get("must_not_call") or []:
        if name in calls:
            return _out(check, "failed", f"{sid} must not call `{name}`")
    for module in check.get("must_import") or []:
        if module.split(".")[0] not in imports:
            return _out(check, "failed", f"{sid} does not import `{module}`")
    for module in check.get("must_not_import") or []:
        if module.split(".")[0] in imports:
            return _out(check, "failed", f"{sid} must not import `{module}`")
    if check.get("no_loops") and loops:
        return _out(check, "failed", f"{sid} uses a loop")
    max_lines = check.get("max_lines")
    if max_lines is not None:
        count = sum(1 for line in text.splitlines()
                    if line.strip() and not line.strip().startswith("#"))
        if count > int(max_lines):
            return _out(check, "failed", f"{sid} has {count} code lines (limit {max_lines})")
    literal = check.get("no_literal_answer")
    if literal:
        expected = ctx["ref"]["values"].get((sid, literal.get("name")))
        if isinstance(expected, (int, float)):
            rtol = float(literal.get("rtol", 1e-4))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                    value = float(node.value)
                    if abs(value) in (0, 1, 2, 10, 100):
                        continue
                    if len(str(abs(value)).replace(".", "").lstrip("0")) < 3:
                        continue
                    if abs(value - float(expected)) <= rtol * max(abs(float(expected)), 1):
                        return _out(check, "failed",
                                    f"{sid} hard-codes the answer ({value})")
    return _out(check, "passed", None)


def eval_runs(check, ctx):
    sid = check.get("at") or ctx.get("default_section") or "_all"
    scope = check.get("scope", "all")
    if scope == "all":
        indexes = list(ctx["cell_status"].keys())
    else:
        indexes = ctx["section_cells"].get(scope) or []
    statuses = [ctx["cell_status"].get(i) for i in indexes]
    errors = sum(1 for s in statuses if s in ("error", "timeout", "syntax_error"))
    if errors <= int(check.get("max_errors", 0)):
        return _out(check, "passed", None)
    min_ok = check.get("min_ok_fraction")
    if min_ok is not None and statuses:
        ok = sum(1 for s in statuses if s == "ok") / len(statuses)
        if ok >= float(min_ok):
            return _out(check, "passed", None)
    return _out(check, "failed", f"{errors} cell(s) failed")


def eval_answered(check, ctx):
    sid = check.get("at") or ctx.get("default_section") or "_all"
    parts = list(ctx["section_markdown"].get(sid) or [])
    for name, value in (ctx["namespace_strings"] or {}).items():
        if name.startswith("answer_"):
            parts.append(str(value))
    placeholders = set(ctx["markdown_placeholders"].get(sid) or [])
    text = "\n".join(parts)
    lines = [ln for ln in text.splitlines()
             if ln.strip() and ln.strip() not in placeholders
             and ln.strip().lower() not in ("your answer here", "todo", "write your answer", "…", "...")]
    words = len(re.findall(r"\w+", " ".join(lines)))
    needed = int(check.get("min_words", 15))
    if words >= needed:
        return _out(check, "passed", None)
    return _out(check, "failed", f"{sid} has {words} words (needs {needed})")


def eval_assert(check, ctx):
    result = (ctx["asserts"] or {}).get(check["id"])
    if result is None:
        return _out(check, "not_run", "the assert did not run")
    if result.get("passed"):
        return _out(check, "passed", None)
    return _out(check, "failed", result.get("message") or "assertion failed")


EVALUATORS = {
    "value": eval_value,
    "section_value": eval_section_value,
    "output": eval_output,
    "function": eval_function,
    "figure": eval_figure,
    "code": eval_code,
    "runs": eval_runs,
    "answered": eval_answered,
    "assert": eval_assert,
}


def evaluate(check, ctx):
    handler = EVALUATORS.get(check.get("kind"))
    if handler is None:
        return _out(check, "unsupported", f"unknown check kind {check.get('kind')}")
    try:
        return handler(check, ctx)
    except Exception as exc:  # noqa: BLE001 - one bad check must not sink the run
        return _out(check, "error", f"check failed: {exc}"[:300])


def _out(check, outcome, message=None, diff=None, fraction=None):
    payload = {
        "id": check.get("id"),
        "kind": check.get("kind"),
        "outcome": outcome,
        "message": message,
        "diff": diff,
    }
    if fraction is not None:
        payload["fraction"] = fraction
    return payload
