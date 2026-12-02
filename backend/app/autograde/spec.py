"""Spec validation, compilation for the runner, and hidden-case generation."""

from __future__ import annotations

import copy
import random
import re

from app.core.errors import Conflict

CHECK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,59}$")
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*){0,2}$")
CHECK_KINDS = {
    "value", "section_value", "output", "function", "figure", "code", "runs",
    "answered", "assert",
}
VISIBILITIES = {"sample", "hidden"}
MAX_CHECKS = 200
MAX_CRITERIA = 50
MAX_DATASETS = 20


def validate_spec(spec: dict, *, rubric_keys: set[str], dataset_slugs: set[str],
                  autograde_mode: str = "review") -> None:
    if not isinstance(spec, dict):
        raise Conflict("SPEC_INVALID", "The grading spec must be an object")
    criteria = spec.get("criteria") or {}
    if len(criteria) > MAX_CRITERIA:
        raise Conflict("SPEC_TOO_LARGE", "Too many criteria")
    check_ids: set[str] = set()
    total_checks = 0
    covered: set[str] = set()
    for key, criterion in criteria.items():
        if key not in rubric_keys:
            raise Conflict("SPEC_UNKNOWN_CRITERION", f"Unknown rubric criterion {key}")
        covered.add(key)
        manual = bool(criterion.get("manual"))
        checks = criterion.get("checks") or []
        if not manual:
            scored = [c for c in checks if c.get("scored", True)]
            if not scored:
                raise Conflict("SPEC_EMPTY_CRITERION",
                               f"Criterion {key} has no scored checks")
            if sum(float(c.get("points", 0)) for c in scored) <= 0:
                raise Conflict("SPEC_EMPTY_CRITERION", f"Criterion {key} has zero points")
        for check in checks:
            total_checks += 1
            _validate_check(check, check_ids)
        for hint in criterion.get("hints") or []:
            _validate_check(hint, check_ids, scored=False)
    if total_checks > MAX_CHECKS:
        raise Conflict("SPEC_TOO_LARGE", "Too many checks")
    for slug in spec.get("datasets") or []:
        if slug not in dataset_slugs:
            raise Conflict("SPEC_UNKNOWN_DATASET", f"Unknown dataset {slug}")
    if len(spec.get("datasets") or []) > MAX_DATASETS:
        raise Conflict("SPEC_TOO_LARGE", "Too many datasets")
    if autograde_mode == "auto_release":
        manual = {k for k, c in criteria.items() if c.get("manual")}
        missing = rubric_keys - covered
        if manual or missing:
            raise Conflict(
                "AUTO_RELEASE_NEEDS_FULL_COVERAGE",
                "Auto-release requires every rubric criterion to be graded automatically",
                {"manual": sorted(manual), "missing": sorted(missing)},
            )


def _validate_check(check: dict, seen: set[str], *, scored: bool = True) -> None:
    cid = str(check.get("id") or "")
    if not CHECK_ID_RE.match(cid):
        raise Conflict("SPEC_BAD_NAME", f"Invalid check id {cid!r}")
    if cid in seen:
        raise Conflict("SPEC_DUPLICATE_CHECK_ID", f"Duplicate check id {cid}")
    seen.add(cid)
    kind = check.get("kind")
    if kind not in CHECK_KINDS:
        raise Conflict("SPEC_INVALID", f"Unknown check kind {kind!r}")
    if scored and float(check.get("points", 0)) <= 0 and check.get("scored", True):
        raise Conflict("SPEC_INVALID", f"Check {cid} must have positive points")
    visibility = check.get("visibility", "hidden")
    if visibility not in VISIBILITIES:
        raise Conflict("SPEC_INVALID", f"Check {cid} has bad visibility")
    name = check.get("name")
    if kind in ("value", "section_value", "function") and name:
        if not NAME_RE.match(str(name)) or "__" in str(name):
            raise Conflict("SPEC_BAD_NAME", f"Check {cid} has an invalid name")
    for field in ("heading_regex",):
        if check.get(field):
            _validate_regex(check[field])
    if kind == "assert":
        code = str(check.get("code") or "")
        if len(code.encode("utf-8")) > 20 * 1024:
            raise Conflict("SPEC_BAD_ASSERT", f"Check {cid} assert is too large")
        try:
            compile(code, "<assert>", "exec")
        except SyntaxError as exc:
            raise Conflict("SPEC_BAD_ASSERT", f"Check {cid}: {exc}") from exc


def _validate_regex(pattern: str) -> None:
    if len(str(pattern)) > 500:
        raise Conflict("SPEC_BAD_REGEX", "Regular expression is too long")
    try:
        re.compile(str(pattern))
    except re.error as exc:
        raise Conflict("SPEC_BAD_REGEX", str(exc)) from exc


def _all_checks(spec: dict):
    for criterion in (spec.get("criteria") or {}).values():
        for check in criterion.get("checks") or []:
            yield check, bool(criterion.get("manual"))
        for hint in criterion.get("hints") or []:
            yield hint, True


def _tag_int(value: int) -> dict:
    return {"t": "int", "v": value}


def _tag_float(value: float) -> dict:
    return {"t": "float", "v": value}


def _arg_tag(value) -> dict:
    if isinstance(value, bool):
        return {"t": "bool", "v": value}
    if isinstance(value, int):
        return _tag_int(value)
    if isinstance(value, float):
        return _tag_float(value)
    if isinstance(value, str):
        return {"t": "str", "v": value}
    if isinstance(value, list):
        return {"t": "list", "v": [_arg_tag(v) for v in value]}
    return {"t": "str", "v": str(value)}


def _generate_value(generator: dict, rng: random.Random):
    kind = generator.get("kind") or generator.get("gen")
    if kind == "int":
        return rng.randint(int(generator.get("lo", 0)), int(generator.get("hi", 10)))
    if kind == "float":
        lo, hi = float(generator.get("lo", 0)), float(generator.get("hi", 1))
        return round(rng.uniform(lo, hi), int(generator.get("decimals", 2)))
    if kind == "choice":
        return rng.choice(list(generator.get("values") or [0]))
    if kind == "str":
        alphabet = generator.get("alphabet") or "abcdefghij"
        lo = int(generator.get("minlen", 1))
        hi = int(generator.get("maxlen", 8))
        return "".join(rng.choice(alphabet) for _ in range(rng.randint(lo, hi)))
    if kind == "list":
        inner = generator.get("item") or {"kind": "int", "lo": 0, "hi": 5}
        lo = int(generator.get("minlen", 1))
        hi = int(generator.get("maxlen", 5))
        return [_generate_value(inner, rng) for _ in range(rng.randint(lo, hi))]
    return 0


def build_function_calls(spec: dict, version: int) -> list[dict]:
    """Example cases plus deterministic hidden cases (inputs only)."""
    calls: list[dict] = []
    for check, _manual in _all_checks(spec):
        if check.get("kind") != "function":
            continue
        name = check.get("name")
        for case in check.get("cases") or []:
            calls.append({
                "check_id": check["id"], "case_id": case.get("id"),
                "function": name,
                "args": [_arg_tag(v) for v in case.get("args") or []],
                "kwargs": {k: _arg_tag(v) for k, v in (case.get("kwargs") or {}).items()},
                "timeout": float(check.get("call_timeout_s", 2)),
            })
        hidden = check.get("hidden") or {}
        count = int(hidden.get("count", 0) or 0)
        generators = hidden.get("generators")
        if not count:
            continue
        rng = random.Random(f"{version}:{check['id']}")
        for i in range(min(count, 50)):
            if generators:
                args = [_generate_value(g, rng) for g in generators]
            else:
                args = _infer_args(check.get("cases") or [], rng)
            calls.append({
                "check_id": check["id"], "case_id": f"hidden-{i + 1}",
                "function": name,
                "args": [_arg_tag(v) for v in args],
                "kwargs": {},
                "timeout": float(check.get("call_timeout_s", 2)),
            })
    return calls


def _infer_args(cases: list[dict], rng: random.Random) -> list:
    if not cases:
        return [rng.randint(1, 10), rng.randint(1, 10)]
    example = cases[0].get("args") or []
    args = []
    for value in example:
        if isinstance(value, bool):
            args.append(rng.choice([True, False]))
        elif isinstance(value, int):
            args.append(rng.randint(max(1, value // 2), max(2, value * 2)))
        elif isinstance(value, float):
            args.append(round(rng.uniform(max(0.1, value * 0.5), max(0.2, value * 1.5)), 2))
        elif isinstance(value, str):
            args.append(value)
        else:
            args.append(value)
    return args


def compile_for_runner(spec: dict, *, version: int, starter_hashes: list[str],
                       dataset_files: dict[str, str], placeholders: dict[str, list[str]]) -> dict:
    exports: list[dict] = []
    capture: list[str] = []
    figures: list[str] = []
    checks_out: list[dict] = []
    asserts: list[dict] = []
    seen_exports: set[tuple[str, str]] = set()
    for criterion in (spec.get("criteria") or {}).values():
        for check in list(criterion.get("checks") or []) + list(criterion.get("hints") or []):
            kind = check.get("kind")
            at = check.get("at") or criterion.get("section") or "_all"
            if kind == "value" and check.get("name"):
                key = (at, check["name"])
                if key not in seen_exports:
                    seen_exports.add(key)
                    exports.append({"name": check["name"], "at": at})
            elif kind == "section_value":
                if at not in capture:
                    capture.append(at)
            elif kind == "figure":
                if at not in figures:
                    figures.append(at)
            elif kind == "assert":
                asserts.append({"id": check["id"], "code": check.get("code", ""), "at": at})
            clean = {k: copy.deepcopy(v) for k, v in check.items()
                     if k not in ("points", "visibility", "scored")}
            clean["at"] = at
            checks_out.append(clean)
    return {
        "schema": 1,
        "runtime": spec.get("runtime") or {},
        "sections": spec.get("sections") or {"mode": "auto", "custom": []},
        "datasets": spec.get("datasets") or [],
        "dataset_files": dataset_files,
        "exports": exports,
        "capture_last_expr": capture,
        "figures": figures,
        "starter_hashes": starter_hashes,
        "checks": checks_out,
        "asserts": asserts,
        "function_calls": build_function_calls(spec, version),
        "markdown_placeholders": placeholders,
    }


def spec_is_stale(spec: dict, rubric_keys: set[str]) -> list[str]:
    reasons = []
    for key in (spec.get("criteria") or {}):
        if key not in rubric_keys:
            reasons.append(f"criterion {key} was removed")
    return reasons
