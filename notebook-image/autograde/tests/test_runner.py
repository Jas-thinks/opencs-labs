"""Runner v2 smoke tests. They run the real judge as a subprocess."""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys

import pytest

from autograde.compare import compare
from autograde.sections import detect


def _notebook() -> dict:
    return {
        "nbformat": 4, "nbformat_minor": 5,
        "metadata": {"kernelspec": {"language": "python", "name": "python3"}},
        "cells": [
            {"cell_type": "markdown", "metadata": {}, "source": "# Q1\nCompute."},
            {"cell_type": "code", "metadata": {}, "execution_count": 1, "source": "x = 1 + 1"},
            {"cell_type": "markdown", "metadata": {}, "source": "## Q2\nAdd."},
            {"cell_type": "code", "metadata": {}, "execution_count": 2,
             "source": "def add(a, b):\n    return a + b\nadd(2, 3)"},
            {"cell_type": "markdown", "metadata": {}, "source": "## Q3\nPrint."},
            {"cell_type": "code", "metadata": {}, "execution_count": 3, "source": "print('hello', 42)"},
        ],
    }


def _spec() -> dict:
    return {
        "schema": 1,
        "runtime": {"cell_timeout_s": 5, "total_timeout_s": 30, "seed": 0, "inputs": []},
        "sections": {"mode": "auto", "custom": []},
        "datasets": [], "starter_hashes": [], "markdown_placeholders": {},
        "exports": [{"name": "x", "at": "q1"}],
        "capture_last_expr": ["q2"], "figures": [],
        "checks": [
            {"id": "q1-x", "kind": "value", "name": "x", "at": "q1", "compare": {}},
            {"id": "q2-last", "kind": "section_value", "at": "q2", "compare": {}},
            {"id": "q2-fn", "kind": "function", "name": "add", "at": "q2",
             "cases": [{"id": "c1", "args": [2, 3], "kwargs": {}}], "hidden": {"count": 0}},
            {"id": "q3-out", "kind": "output", "at": "q3", "mode": "contains", "expected": "hello"},
            {"id": "assert", "kind": "assert", "at": "q1", "code": "assert x == 2"},
        ],
        "asserts": [{"id": "assert", "code": "assert x == 2", "timeout": 5}],
    }


def _run(mode: str, staging: str) -> dict:
    runner_dir = str(pathlib.Path(__file__).resolve().parents[2])
    cmd = [
        sys.executable, "-I", "-c",
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from autograde.__main__ import main; raise SystemExit(main(sys.argv[2:]))",
        runner_dir, mode, staging,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    line = next((ln for ln in proc.stdout.splitlines()
                 if ln.startswith("###OPENCE_AUTOGRADE###")), None)
    assert line is not None, f"no result line; stderr={proc.stderr[-2000:]}"
    return json.loads(line[len("###OPENCE_AUTOGRADE###"):])


def test_reference_then_grade(tmp_path):
    staging = tmp_path / "run"
    staging.mkdir()
    spec = _spec()
    # Compile function calls the same way the backend does.
    spec["function_calls"] = [
        {"check_id": "q2-fn", "case_id": "c1", "function": "add", "args": [
            {"t": "int", "v": 2}, {"t": "int", "v": 3}], "kwargs": {}, "timeout": 2},
    ]
    (staging / "submission.ipynb").write_text(json.dumps(_notebook()))
    (staging / "spec.json").write_text(json.dumps(spec))

    reference = _run("reference", str(staging))
    assert reference["status"] == "ok"
    shutil.copytree(staging / "reference_out", staging / "reference")

    (staging / "spec.json").write_text(json.dumps(spec))
    graded = _run("grade", str(staging))
    outcomes = {check["id"]: check["outcome"] for check in graded["checks"]}
    assert outcomes == {
        "q1-x": "passed", "q2-last": "passed", "q2-fn": "passed",
        "q3-out": "passed", "assert": "passed",
    }


def test_sections_detect_headings_and_tags():
    cells = [
        {"index": 0, "cell_type": "markdown", "source": "## Q1 Load", "tags": []},
        {"index": 1, "cell_type": "code", "source": "x = 1", "tags": []},
        {"index": 2, "cell_type": "code", "source": "# Q2 Filter", "tags": []},
    ]
    detected = detect(cells)
    assert detected["section_of"][1] == "q1"
    assert detected["section_of"][2] == "q2"


@pytest.mark.parametrize("expected,got,passed", [
    (2, 2, True),
    (1.0, 1, True),
    (True, 1, False),
    ("a", "a", True),
    ([1, 2], [1, 2.0], True),
])
def test_compare_scalars(expected, got, passed):
    outcome, _message, _diff = compare(expected, got, {})
    assert (outcome == "passed") is passed
