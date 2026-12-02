"""Out-of-process check evaluation.

Kept separate from the judge so pandas/pyarrow are never resident at the same
time as the student process (a 512 MiB cgroup cannot hold both).
"""

from __future__ import annotations

import json
import sys

from autograde import checks


def main() -> int:
    # argv: ['-c', runner_dir, request_path, result_path]
    request_path, result_path = sys.argv[2], sys.argv[3]
    with open(request_path, "r", encoding="utf-8") as handle:
        request = json.load(handle)
    from autograde.judge import _load_reference

    ref = _load_reference(request.get("ref_dir") or "")

    sections = {sid: {**sec, "status": "done"}
                for sid, sec in (request.get("sections") or {}).items()}
    for sid in request.get("section_cells") or {}:
        sections.setdefault(sid, {"id": sid, "status": "not_run", "exports": []})

    cell_status: dict[int, str] = {}
    cell_meta: dict[int, dict] = {}
    for cell in request.get("cells") or []:
        cell_status[cell["index"]] = cell.get("status")
        cell_meta[cell["index"]] = cell

    calls: dict[str, dict] = {}
    for call in request.get("calls") or []:
        calls.setdefault(call["check_id"], {})[call["case_id"]] = call

    ctx = {
        "out_dir": request["out_dir"],
        "sections": sections,
        "section_cells": request.get("section_cells") or {},
        "section_sources": request.get("section_sources") or {},
        "section_markdown": request.get("section_markdown") or {},
        "markdown_placeholders": request.get("markdown_placeholders") or {},
        "namespace_strings": {},
        "cell_status": cell_status,
        "cell_meta": cell_meta,
        "calls": calls,
        "asserts": request.get("asserts") or {},
        "ref": ref,
    }
    results = [checks.evaluate(check, ctx) for check in request["spec"].get("checks") or []]
    with open(result_path, "w", encoding="utf-8") as handle:
        json.dump({"checks": results}, handle, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
