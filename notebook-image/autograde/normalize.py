"""Notebook loading, version conversion, and source normalisation."""

from __future__ import annotations

import hashlib
import json
import re

MAX_CELLS = 2000
MAX_CELL_BYTES = 200 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024

_LINE_MAGIC = re.compile(r"^(\s*)[%!]")
_CELL_MAGIC = re.compile(r"^\s*%%(\w+)")
_SKIP_CELL_MAGICS = {"bash", "sh", "html", "javascript", "js", "jsx", "latex", "markdown",
                     "perl", "ruby", "script", "svg", "sql", "writefile", "file",
                     "python2", "python3", "cython", "r", "julia"}
_TRANSPARENT_CELL_MAGICS = {"time", "timeit", "capture", "prun", "debug"}


def _join_source(value) -> str:
    if isinstance(value, list):
        return "".join(str(part) for part in value)
    return str(value or "")


def _transform(source: str) -> tuple[str | None, str | None]:
    """Return (transformed, note). ``None`` means the cell is skipped."""
    # Cell magics are handled explicitly: executing them needs IPython internals.
    for line in source.splitlines():
        if not line.strip():
            continue
        match = _CELL_MAGIC.match(line)
        if match:
            name = match.group(1)
            if name in _TRANSPARENT_CELL_MAGICS:
                # Drop only the magic line; the body still runs.
                rest = source.split("\n", 1)[1] if "\n" in source else ""
                return _transform(rest)
            return None, f"cell_magic_skipped:{name}"
        break
    try:  # pragma: no cover - depends on IPython being installed
        from IPython.core.inputtransformer2 import TransformerManager

        transformed = TransformerManager().transform_cell(source)
        return transformed, None
    except Exception:  # noqa: BLE001 - fall back to the v1 line rules
        pass
    lines = []
    for line in source.splitlines():
        if _LINE_MAGIC.match(line) and not line.lstrip().startswith(("%%",)):
            indent = _LINE_MAGIC.match(line).group(1)
            lines.append(indent + "pass")
        else:
            lines.append(line)
    return "\n".join(lines), None


def _kernel_language(document: dict) -> tuple[str, list[str]]:
    meta = document.get("metadata") or {}
    names = []
    ks = meta.get("kernelspec") or {}
    li = meta.get("language_info") or {}
    for value in (ks.get("language"), li.get("name"), ks.get("name")):
        if value:
            names.append(str(value).lower())
    for name in names:
        if name.startswith(("python", "py")):
            return "python", []
    if names:
        return names[0], names
    return "python", []


def normalise(document: dict, starter_hashes: list[str] | None = None) -> dict:
    notes: list[dict] = []

    version = document.get("nbformat")
    if version == 3:
        try:  # pragma: no cover - nbformat present in the notebook environment
            import nbformat

            document = nbformat.convert(nbformat.from_dict(document), 4)
            notes.append({"code": "converted_from_v3", "detail": ""})
        except Exception as exc:  # noqa: BLE001
            return {"status": "unsupported_format", "notes": notes + [{
                "code": "convert_failed", "detail": str(exc)}], "cells": [], "language": "python"}
    elif version not in (4, None):
        return {"status": "unsupported_format", "notes": notes, "cells": [], "language": "python"}

    language, names = _kernel_language(document)
    if language != "python":
        notes.append({"code": "wrong_language", "detail": language})
        return {"status": "wrong_language", "notes": notes, "cells": [], "language": language}

    raw_cells = document.get("cells") or []
    if len(raw_cells) > MAX_CELLS:
        return {"status": "too_large", "notes": notes + [{
            "code": "too_many_cells", "detail": str(len(raw_cells))}], "cells": [], "language": language}

    cells: list[dict] = []
    total = 0
    for index, cell in enumerate(raw_cells):
        cell_type = cell.get("cell_type")
        if cell_type not in ("code", "markdown"):
            continue
        source = _join_source(cell.get("source"))
        total += len(source.encode("utf-8", "replace"))
        if cell_type == "code" and len(source.encode("utf-8", "replace")) > MAX_CELL_BYTES:
            return {"status": "too_large", "notes": notes + [{
                "code": "cell_too_large", "detail": str(index)}], "cells": [], "language": language}
        cells.append({
            "index": index,
            "cell_type": cell_type,
            "source": source,
            "execution_count": cell.get("execution_count"),
            "tags": list((cell.get("metadata") or {}).get("tags") or []),
        })
    if total > MAX_TOTAL_BYTES:
        return {"status": "too_large", "notes": notes + [{
            "code": "code_too_large", "detail": str(total)}], "cells": [], "language": language}

    # Out-of-order detection (warning only).
    counts = [c["execution_count"] for c in cells
              if c["cell_type"] == "code" and isinstance(c["execution_count"], int)]
    if any(b <= a for a, b in zip(counts, counts[1:])):
        notes.append({"code": "out_of_order", "detail": "non-increasing execution_count"})

    hashes: list[str] = []
    for cell in cells:
        if cell["cell_type"] != "code":
            continue
        transformed, note = _transform(cell["source"])
        cell["transformed"] = transformed
        cell["skip_note"] = note
        digest = hashlib.sha256(cell["source"].strip().encode("utf-8", "replace")).hexdigest()
        cell["hash"] = digest
        hashes.append(digest)

    if starter_hashes and sorted(hashes) == sorted(starter_hashes):
        notes.append({"code": "unchanged_from_starter", "detail": ""})

    return {
        "status": "ok",
        "notes": notes,
        "cells": cells,
        "language": language,
        "code_hashes": hashes,
    }


def read_document(path: str) -> dict:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return json.load(handle)
