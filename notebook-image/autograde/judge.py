"""Judge: orchestrates the student process and evaluates the checks."""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time

from autograde import STUDENT_BOOTSTRAP, RUNNER_VERSION
from autograde import checks as check_mod
from autograde import normalize, sections
from autograde.compare import MISSING, load_export
from autograde.result import fallback_error


def _read_json(path: str):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _build_plan(spec: dict, norm: dict, section_map: dict, out_dir: str, home: str) -> dict:
    cells = []
    markdown: dict[str, list[str]] = {}
    sources: dict[str, list[str]] = {}
    section_cells: dict[str, list[int]] = {}
    last_cell: dict[str, int] = {}

    code_cells = [c for c in norm["cells"] if c["cell_type"] == "code"]
    for cell in norm["cells"]:
        sid = section_map["section_of"].get(cell["index"], "_all")
        section_cells.setdefault(sid, []).append(cell["index"])
        if cell["cell_type"] == "markdown":
            markdown.setdefault(sid, []).append(cell["source"])
            continue
        sources.setdefault(sid, []).append(cell.get("transformed") or "")
        last_cell[sid] = cell["index"]
        cells.append({
            "index": cell["index"],
            "section": sid,
            "source": cell.get("transformed"),
            "skip_note": cell.get("skip_note"),
        })

    return {
        "cells": cells,
        "section_last_cell": last_cell,
        "exports": spec.get("exports") or [],
        "capture_last_expr": spec.get("capture_last_expr") or [],
        "figures": spec.get("figures") or [],
        "cell_timeout_s": spec.get("runtime", {}).get("cell_timeout_s", 20),
        "total_timeout_s": spec.get("runtime", {}).get("total_timeout_s", 120),
        "seed": spec.get("runtime", {}).get("seed", 0),
        "inputs": spec.get("runtime", {}).get("inputs") or [],
        "out_dir": out_dir,
        "home": home,
    }, {"markdown": markdown, "sources": sources, "section_cells": section_cells}


def _spawn(spec: dict, plan: dict, staging: str, runner_dir: str):
    run_dir = os.path.join(staging, "run")
    os.makedirs(run_dir, exist_ok=True)
    stderr_path = os.path.join(staging, "out", "student.stderr")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": plan["home"],
        "TMPDIR": "/tmp",
        "MPLBACKEND": "Agg",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    proc = subprocess.Popen(
        [sys.executable, "-I", "-c", STUDENT_BOOTSTRAP, runner_dir],
        cwd=run_dir,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=open(stderr_path, "w", encoding="utf-8"),
        start_new_session=True,
        text=True,
        bufsize=1,
    )
    proc.stdin.write(json.dumps({"type": "plan", "plan": plan, **plan}) + "\n")
    proc.stdin.flush()
    return proc


def _start_reader(proc) -> queue.Queue:
    q: queue.Queue = queue.Queue()

    def _reader():
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    q.put(json.loads(line))
                except json.JSONDecodeError:
                    continue
        finally:
            q.put(None)

    threading.Thread(target=_reader, daemon=True).start()
    return q


def _collect(q: queue.Queue, proc, timeout: float, *,
             stop_on: set[str] | None = None) -> tuple[list[dict], str]:
    messages: list[dict] = []
    deadline = time.monotonic() + timeout
    exit_reason = "done"
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            exit_reason = "killed_total_timeout"
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            break
        try:
            message = q.get(timeout=min(remaining, 1.0))
        except queue.Empty:
            if proc.poll() is not None:
                while True:
                    try:
                        item = q.get_nowait()
                    except queue.Empty:
                        break
                    if item is not None:
                        messages.append(item)
                break
            continue
        if message is None:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
            break
        messages.append(message)
        if stop_on and message.get("type") in stop_on:
            return messages, "running"
    if exit_reason == "done" and proc.returncode not in (0, None, -9):
        exit_reason = "died"
    return messages, exit_reason


def _load_reference(ref_dir: str) -> dict:
    ref = {"values": {}, "section_values": {}, "outputs": {}, "figures": {}, "functions": {}}
    if not ref_dir or not os.path.isdir(ref_dir):
        return ref
    manifest_path = os.path.join(ref_dir, "manifest.json")
    if not os.path.exists(manifest_path):
        return ref
    manifest = _read_json(manifest_path)
    for item in manifest.get("values") or []:
        ref["values"][(item["section"], item["name"])] = load_export(ref_dir, item["meta"])
    for item in manifest.get("section_values") or []:
        ref["section_values"][item["section"]] = load_export(ref_dir, item["meta"])
    for item in manifest.get("functions") or []:
        ref["functions"][(item["check_id"], item["case_id"])] = load_export(ref_dir, item["meta"])
    ref["outputs"] = manifest.get("outputs") or {}
    ref["figures"] = manifest.get("figures") or {}
    ref["call_messages"] = manifest.get("call_messages") or {}
    return ref


def _context(spec, norm, section_map, messages, staging, ref, asserts_results):
    out_dir = os.path.join(staging, "out")
    cells_meta = {}
    cell_status = {}
    sections_out = {}
    calls: dict[str, dict] = {}
    asserts = asserts_results
    for message in messages:
        kind = message.get("type")
        if kind == "cell":
            cell_status[message["index"]] = message.get("status")
            cells_meta[message["index"]] = message
        elif kind == "section":
            sections_out[message["id"]] = {**message, "status": "done"}
        elif kind == "call":
            calls.setdefault(message["check_id"], {})[message["case_id"]] = message
        elif kind == "asserts":
            asserts = {item["id"]: item for item in message.get("items") or []}

    # Sections that never reported are "not_run".
    for sid in section_map["sections"]:
        sections_out.setdefault(sid, {"id": sid, "status": "not_run", "exports": []})

    _, extra = _build_plan(spec, norm, section_map, out_dir, os.path.join(staging, "home"))
    return {
        "out_dir": out_dir,
        "sections": sections_out,
        "section_cells": extra["section_cells"],
        "section_sources": extra["sources"],
        "section_markdown": extra["markdown"],
        "markdown_placeholders": spec.get("markdown_placeholders") or {},
        "namespace_strings": {},
        "cell_status": cell_status,
        "cell_meta": cells_meta,
        "calls": calls,
        "asserts": asserts or {},
        "ref": ref,
    }


def run(mode: str, staging: str) -> dict:
    started = time.monotonic()
    runner_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec_path = os.path.join(staging, "spec.json")
    spec = _read_json(spec_path)
    try:
        os.unlink(spec_path)
    except OSError:
        pass

    submission_path = os.path.join(staging, "submission.ipynb")
    document = normalize.read_document(submission_path)
    norm = normalize.normalise(document, spec.get("starter_hashes"))

    if norm["status"] != "ok":
        return {
            "status": norm["status"],
            "duration_s": time.monotonic() - started,
            "cells": [], "sections": {}, "checks": [],
            "notes": norm["notes"], "process": {"exit": "done"},
        }

    section_map = sections.detect(norm["cells"], spec.get("sections", {}).get("mode", "auto"),
                                  spec.get("sections", {}).get("custom"))
    notes = list(norm["notes"]) + list(section_map.get("notes") or [])

    out_dir = os.path.join(staging, "out")
    home = os.path.join(staging, "home")
    for sub in ("values", "sections", "calls", "figures", "stdout"):
        os.makedirs(os.path.join(out_dir, sub), exist_ok=True)
    os.makedirs(home, exist_ok=True)

    plan, _extra = _build_plan(spec, norm, section_map, out_dir, home)

    ref_dir = os.path.join(staging, "reference")

    budget = float(plan["total_timeout_s"]) + 15
    proc = _spawn(spec, plan, staging, runner_dir)
    message_queue = _start_reader(proc)
    messages, exit_reason = _collect(message_queue, proc, budget, stop_on={"executed"})

    if exit_reason == "running":
        # The student has executed the notebook and is waiting for work.
        calls = spec.get("function_calls") or []
        asserts = spec.get("asserts") or []
        try:
            proc.stdin.write(json.dumps({"type": "calls", "calls": calls}) + "\n")
            proc.stdin.write(json.dumps({"type": "asserts", "asserts": asserts}) + "\n")
            proc.stdin.write(json.dumps({"type": "done"}) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, ValueError):
            pass
        more, exit_reason = _collect(message_queue, proc, budget)
        messages.extend(more)
    try:
        proc.stdin.close()
    except Exception:  # noqa: BLE001
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        if exit_reason == "done":
            exit_reason = "died"

    if mode == "grade":
        # Evaluate out of process: pandas/pyarrow must never be resident at the
        # same time as the student or the worker inside a 512 MiB cgroup.
        results, eval_error = _evaluate_external(
            runner_dir, staging, spec, _extra, messages, ref_dir)
        if eval_error:
            notes.append({"code": "evaluator_failed", "detail": eval_error[-500:]})
        return {
            "status": "ok",
            "duration_s": time.monotonic() - started,
            "cells": [m for m in messages if m.get("type") == "cell"],
            "sections": {sid: {"found_by": meta.get("found_by"), "cells": meta.get("cells")}
                         for sid, meta in section_map["sections"].items()},
            "checks": results,
            "notes": notes,
            "process": {"exit": exit_reason},
        }

    ctx = _context(spec, norm, section_map, messages, staging, {}, {})
    if mode == "reference":
        return _reference_result(spec, norm, section_map, ctx, messages, staging, notes, started)
    return _probe_result(spec, norm, section_map, ctx, notes, started)


def _evaluate_external(runner_dir, staging, spec, extra, messages, ref_dir):
    sections = {m["id"]: m for m in messages if m.get("type") == "section"}
    cells = [m for m in messages if m.get("type") == "cell"]
    calls = [m for m in messages if m.get("type") == "call"]
    asserts = {}
    for message in messages:
        if message.get("type") == "asserts":
            asserts = {item["id"]: item for item in message.get("items") or []}

    request = {
        "spec": spec,
        "out_dir": os.path.join(staging, "out"),
        "ref_dir": ref_dir,
        "sections": sections,
        "cells": cells,
        "calls": calls,
        "asserts": asserts,
        "section_cells": extra["section_cells"],
        "section_sources": extra["sources"],
        "section_markdown": extra["markdown"],
        "markdown_placeholders": spec.get("markdown_placeholders") or {},
    }
    request_path = os.path.join(staging, "eval_request.json")
    result_path = os.path.join(staging, "eval_result.json")
    with open(request_path, "w", encoding="utf-8") as handle:
        json.dump(request, handle, default=str)
    from autograde import EVAL_BOOTSTRAP

    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": os.path.join(staging, "home"),
        "TMPDIR": "/tmp",
        "MPLBACKEND": "Agg",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
    }
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", EVAL_BOOTSTRAP, runner_dir, request_path, result_path],
            cwd=staging, env=env, capture_output=True, text=True, timeout=180, check=False,
        )
        if os.path.exists(result_path):
            with open(result_path, "r", encoding="utf-8") as handle:
                return json.load(handle).get("checks") or [], None
        return [], (proc.stderr or "")[-1000:] or f"evaluator rc={proc.returncode}"
    except Exception as exc:  # noqa: BLE001
        return [], f"{type(exc).__name__}: {exc}"


def _reference_result(spec, norm, section_map, ctx, messages, staging, notes, started):
    """Write reference_out/ with everything grade mode needs."""
    out_dir = ctx["out_dir"]
    ref_out = os.path.join(staging, "reference_out")
    for sub in ("values", "calls"):
        os.makedirs(os.path.join(ref_out, sub), exist_ok=True)
    manifest = {"runner_version": RUNNER_VERSION, "values": [], "section_values": [],
                "functions": [], "outputs": {}, "figures": {}, "starter_hashes": [],
                "cell_hashes": norm.get("code_hashes") or [], "hidden_calls": []}

    def copy_file(rel: str) -> str:
        src = os.path.join(out_dir, rel)
        dst = os.path.join(ref_out, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            with open(src, "rb") as s, open(dst, "wb") as d:
                d.write(s.read())
        except OSError:
            pass
        return rel

    for sid, sec in ctx["sections"].items():
        for item in sec.get("exports") or []:
            if item.get("status") == "ok" and item.get("file"):
                copy_file(item["file"])
                manifest["values"].append({"section": sid, "name": item["name"], "meta": item})
        last = sec.get("last_expr")
        if last and last.get("status") == "ok" and last.get("file"):
            copy_file(last["file"])
            manifest["section_values"].append({"section": sid, "meta": last})
        path = sec.get("stdout_file")
        if path:
            try:
                with open(os.path.join(out_dir, path), "r", encoding="utf-8") as handle:
                    manifest["outputs"][sid] = handle.read()
            except OSError:
                pass
        fig_path = sec.get("figures_file")
        if fig_path:
            try:
                with open(os.path.join(out_dir, fig_path), "r", encoding="utf-8") as handle:
                    manifest["figures"][sid] = json.load(handle).get("figures") or []
            except (OSError, ValueError):
                pass

    for message in messages:
        if message.get("type") != "call" or message.get("status") != "ok":
            continue
        result = message.get("result") or {}
        if result.get("status") == "ok" and result.get("file"):
            copy_file(result["file"])
            manifest["functions"].append({
                "check_id": message["check_id"], "case_id": message["case_id"], "meta": result})

    with open(os.path.join(ref_out, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, default=str)

    return {
        "status": "ok",
        "mode": "reference",
        "duration_s": time.monotonic() - started,
        "cells": [m for m in messages if m.get("type") == "cell"],
        "sections": {sid: {"found_by": meta.get("found_by"), "cells": meta.get("cells")}
                     for sid, meta in section_map["sections"].items()},
        "checks": [],
        "notes": notes,
        "process": {"exit": "done"},
        "reference_out": ref_out,
    }


def _probe_result(spec, norm, section_map, ctx, notes, started):
    probe: dict[str, dict] = {}
    for sid, sec in ctx["sections"].items():
        entries = []
        for item in sec.get("exports") or []:
            entries.append({k: item.get(k) for k in ("name", "status", "kind", "type", "note")})
        probe[sid] = {
            "exports": entries,
            "has_last_expr": bool(sec.get("last_expr")),
            "figure_file": sec.get("figures_file"),
            "stdout_file": sec.get("stdout_file"),
            "markdown": ctx["section_markdown"].get(sid) or [],
        }
    return {
        "status": "ok", "mode": "probe",
        "duration_s": time.monotonic() - started,
        "cells": [m for m in ctx["cell_meta"].values()],
        "sections": {sid: {"found_by": meta.get("found_by"), "cells": meta.get("cells")}
                     for sid, meta in section_map["sections"].items()},
        "probe": probe, "checks": [], "notes": notes, "process": {"exit": "done"},
    }
