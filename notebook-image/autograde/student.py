"""Student process: executes the notebook top to bottom and exports answers.

Protocol (JSON lines over the stdin/stdout pipes to the judge):
  judge -> student  {"type": "plan", ...}
  student -> judge  {"type": "cell"|"section"|"executed"|"call"|"asserts"}
  judge -> student  {"type": "calls"|"asserts"|"done"}
"""

from __future__ import annotations

import ast
import builtins
import copy
import io
import json
import os
import random
import signal
import sys
import time
import traceback

from autograde import exporters
from autograde.guards import (
    CappedWriter,
    DeadlineExceeded,
    DisplayRecorder,
    FigureRecorder,
    StdinNotAvailableError,
    block_network,
    install_input,
    install_ipython_shim,
    install_matplotlib,
    install_resolver,
    scrub_environment,
    seed_all,
)
from autograde.compare import _decode


_private = os.dup(1)
_devnull = os.open(os.devnull, os.O_WRONLY)
os.dup2(_devnull, 1)
_proto = os.fdopen(_private, "w", buffering=1, encoding="utf-8")


def emit(payload: dict) -> None:
    _proto.write(json.dumps(payload, default=str) + "\n")


class Deadline:
    def __init__(self, seconds: float) -> None:
        self.seconds = max(0.1, float(seconds))

    def __enter__(self):
        def _raise(_signum, _frame):
            raise DeadlineExceeded()

        self._old = signal.signal(signal.SIGALRM, _raise)
        signal.setitimer(signal.ITIMER_REAL, self.seconds)
        return self

    def __exit__(self, *_exc):
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, self._old)
        return False


def _short_tb(exc: BaseException, limit: int = 6) -> str:
    frames = traceback.format_exception(type(exc), exc, exc.__traceback__)
    lines = []
    for frame in frames[-limit:]:
        for line in frame.splitlines():
            if line.startswith("  File ") and "<cell " not in line and "autograde" in line:
                continue
            lines.append(line)
    return "\n".join(lines)[:4000]


def _compile_cell(source: str, file_name: str, capture_last: bool) -> tuple[object, bool]:
    tree = ast.parse(source, filename=file_name)
    captured = False
    if capture_last and tree.body and isinstance(tree.body[-1], ast.Expr):
        expr = tree.body[-1]
        if not (isinstance(expr.value, ast.Call) and isinstance(expr.value.func, ast.Name)
                and expr.value.func.id in ("print", "display")):
            assign = ast.Assign(targets=[ast.Name(id="__ag_last__", ctx=ast.Store())],
                                value=expr.value)
            ast.copy_location(assign, expr)
            ast.fix_missing_locations(assign)
            tree.body[-1] = assign
            captured = True
    return compile(tree, file_name, "exec"), captured


def _resolve(namespace: dict, name: str):
    if "." not in name:
        return namespace.get(name, _MISSING)
    parts = name.split(".")
    obj = namespace.get(parts[0], _MISSING)
    for part in parts[1:]:
        if obj is _MISSING:
            return _MISSING
        try:
            obj = getattr(obj, part)
        except Exception:  # noqa: BLE001
            return _MISSING
    return obj


_MISSING = object()


def _call_target(namespace: dict, name: str):
    if "." in name:
        head, _, attr = name.partition(".")
        base = namespace.get(head, _MISSING)
        if base is _MISSING:
            return _MISSING
        if isinstance(base, type):
            try:
                base = base()
            except Exception:  # noqa: BLE001
                return _MISSING
        try:
            return getattr(base, attr)
        except Exception:  # noqa: BLE001
            return _MISSING
    return namespace.get(name, _MISSING)


def _sanitize(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "_-. " else "_" for ch in name).replace(" ", "_")


def main() -> int:
    proto_in = sys.stdin
    line = proto_in.readline()
    if not line:
        return 2
    plan = json.loads(line)
    instructions = plan.get("plan", plan)

    scrub_environment(instructions.get("home") or "/tmp")
    seed_all(int(instructions.get("seed", 0)))
    install_input(list(instructions.get("inputs") or []))
    install_resolver(os.getcwd())
    block_network()
    display = DisplayRecorder()
    figures = FigureRecorder()
    install_matplotlib(figures)

    namespace: dict = {"__name__": "__main__", "__builtins__": builtins}
    install_ipython_shim(namespace, display)

    out_dir = instructions.get("out_dir") or "/tmp/out"
    for sub in ("values", "sections", "calls", "figures", "stdout"):
        os.makedirs(os.path.join(out_dir, sub), exist_ok=True)

    cells = instructions.get("cells") or []
    cell_timeout = float(instructions.get("cell_timeout_s", 20))
    capture_sections = set(instructions.get("capture_last_expr") or [])
    figure_sections = set(instructions.get("figures") or [])
    section_last = {str(k): v for k, v in (instructions.get("section_last_cell") or {}).items()}
    exports = instructions.get("exports") or []
    section_order: list[str] = []
    section_stdout: dict[str, CappedWriter] = {}
    section_started = time.monotonic()
    total_deadline = time.monotonic() + float(instructions.get("total_timeout_s", 120))

    def export_for(section: str) -> list[dict]:
        results = []
        for item in exports:
            if item.get("at") != section:
                continue
            name = item["name"]
            value = _resolve(namespace, name)
            if value is _MISSING:
                results.append({"name": name, "status": "missing", "kind": "none", "type": "missing"})
                continue
            stem = _sanitize(f"{section}__{name}")
            exported = exporters.export_value(value, os.path.join(out_dir, "values"), stem)
            if exported.get("file"):
                exported["file"] = "values/" + exported["file"]
            exported["name"] = name
            results.append(exported)
        return results

    def finalize_section(section: str | None) -> None:
        if section is None:
            return
        meta = {"type": "section", "id": section}
        meta["exports"] = export_for(section)
        if section in capture_sections:
            value = namespace.get("__ag_last__", _MISSING)
            if value is not _MISSING:
                stem = _sanitize(f"{section}__last_expr")
                exported = exporters.export_value(value, os.path.join(out_dir, "values"), stem)
                if exported.get("file"):
                    exported["file"] = "values/" + exported["file"]
                exported["name"] = "last_expr"
                meta["last_expr"] = exported
        if section in figure_sections:
            figures.snap_open()
            summaries = figures.take()
            if summaries:
                path = os.path.join(out_dir, "figures", f"{section}.json")
                with open(path, "w", encoding="utf-8") as handle:
                    json.dump({"figures": summaries}, handle, default=str)
                meta["figures_file"] = f"figures/{section}.json"
        writer = section_stdout.get(section)
        text = (writer.getvalue() if writer else "") + display.take()
        path = os.path.join(out_dir, "stdout", f"{section}.txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text[:256 * 1024])
        meta["stdout_file"] = f"stdout/{section}.txt"
        emit(meta)

    current: str | None = None
    for cell in cells:
        section = cell.get("section") or "_all"
        if section != current:
            finalize_section(current)
            current = section
            section_order.append(section)
            section_stdout.setdefault(section, CappedWriter(256 * 1024))
        index = cell["index"]
        source = cell.get("source")
        if source is None:
            emit({"type": "cell", "index": index, "section": section, "status": "skipped",
                  "seconds": 0.0, "note": cell.get("skip_note")})
            continue
        if time.monotonic() > total_deadline:
            emit({"type": "cell", "index": index, "section": section, "status": "timeout",
                  "seconds": 0.0, "note": "total_timeout"})
            break
        started = time.monotonic()
        is_last = section_last.get(section) == index
        capture = is_last and section in capture_sections
        try:
            code, _captured = _compile_cell(source, f"<cell {index}>", capture)
        except SyntaxError as exc:
            emit({"type": "cell", "index": index, "section": section, "status": "syntax_error",
                  "seconds": time.monotonic() - started, "ename": "SyntaxError",
                  "evalue": str(exc), "tb": _short_tb(exc)})
            continue
        stdout = CappedWriter()
        stderr = CappedWriter()
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = stdout, stderr
        status, ename, evalue, tb, note = "ok", None, None, None, None
        try:
            with Deadline(cell_timeout):
                exec(code, namespace)  # noqa: S102 - this is the sandbox's purpose
        except DeadlineExceeded:
            status, ename, evalue = "timeout", "Timeout", f"cell exceeded {cell_timeout:.0f}s"
        except SystemExit as exc:
            status, ename, evalue, note = "error", "SystemExit", str(exc), "exit_called"
        except KeyboardInterrupt:
            status, ename, evalue = "error", "KeyboardInterrupt", "interrupted"
        except BaseException as exc:  # noqa: BLE001 - notebook errors are expected
            status = "error"
            ename = type(exc).__name__
            evalue = str(exc)[:1000]
            tb = _short_tb(exc)
            if isinstance(exc, StdinNotAvailableError):
                note = "stdin_unavailable"
            elif isinstance(exc, NameError):
                missing = getattr(exc, "name", None) or ""
                for later in cells:
                    if later.get("index", 0) > index and missing:
                        pattern = f"{missing}"
                        src = later.get("source") or ""
                        if any(ln.strip().startswith(f"{pattern} ") for ln in src.splitlines()):
                            note = f"defined_later:{later['index']}"
                            break
        finally:
            sys.stdout, sys.stderr = old_out, old_err
        text = stdout.getvalue() + stderr.getvalue()
        if text:
            section_stdout.setdefault(section, CappedWriter(256 * 1024)).write(text)
        emit({"type": "cell", "index": index, "section": section, "status": status,
              "seconds": time.monotonic() - started, "ename": ename, "evalue": evalue,
              "tb": tb, "note": note, "stdout_bytes": len(text)})
    finalize_section(current)
    emit({"type": "executed", "cells_run": len(cells), "seconds": time.monotonic() - section_started,
          "sections": section_order})

    calls_dir = os.path.join(out_dir, "calls")
    while True:
        line = proto_in.readline()
        if not line:
            break
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = message.get("type")
        if kind == "calls":
            for call in message.get("calls") or []:
                check_id, case_id = call.get("check_id"), call.get("case_id")
                target = _call_target(namespace, str(call.get("function", "")))
                if target is _MISSING:
                    emit({"type": "call", "check_id": check_id, "case_id": case_id,
                          "status": "missing", "ename": "NameError",
                          "evalue": f"{call.get('function')} is not defined"})
                    continue
                args = [_decode(arg) for arg in call.get("args") or []]
                kwargs = {str(k): _decode(v) for k, v in (call.get("kwargs") or {}).items()}
                try:
                    with Deadline(float(call.get("timeout", 2))):
                        result = target(*copy.deepcopy(args), **copy.deepcopy(kwargs))
                except DeadlineExceeded:
                    emit({"type": "call", "check_id": check_id, "case_id": case_id,
                          "status": "timeout", "ename": "Timeout", "evalue": "call timed out"})
                except BaseException as exc:  # noqa: BLE001
                    emit({"type": "call", "check_id": check_id, "case_id": case_id,
                          "status": "error", "ename": type(exc).__name__,
                          "evalue": str(exc)[:500]})
                else:
                    stem = _sanitize(f"{check_id}__{case_id}")
                    meta = exporters.export_value(result, calls_dir, stem)
                    if meta.get("file"):
                        meta["file"] = "calls/" + meta["file"]
                    emit({"type": "call", "check_id": check_id, "case_id": case_id,
                          "status": "ok", "result": meta})
        elif kind == "asserts":
            results = []
            for item in message.get("asserts") or []:
                scratch = dict(namespace)
                try:
                    with Deadline(float(item.get("timeout", 5))):
                        exec(compile(item.get("code", ""), "<assert>", "exec"), scratch)  # noqa: S102
                except DeadlineExceeded:
                    results.append({"id": item.get("id"), "passed": False, "message": "timed out"})
                except BaseException as exc:  # noqa: BLE001
                    results.append({"id": item.get("id"), "passed": False,
                                    "message": f"{type(exc).__name__}: {exc}"[:500]})
                else:
                    results.append({"id": item.get("id"), "passed": True, "message": ""})
            emit({"type": "asserts", "items": results})
        elif kind == "done":
            break

    _proto.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
