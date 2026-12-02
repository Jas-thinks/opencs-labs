"""Section detection.

Precedence: cell tag > markdown heading > first code comment. The first marker
for an id opens it; a later duplicate of the same id is ignored. Cells before the
first marker form ``_preamble``.
"""

from __future__ import annotations

import re

_NUM = r"(\d+[a-z]?)"
_WORDS = r"(?:Q|Question|Exercise|Ex\.?|Task|Problem|Part)"

_TAG_RE = re.compile(rf"^(?:q|question|ex|exercise|task|part)[-_ ]?{_NUM}$", re.I)
_MD_RE = re.compile(rf"^\s*#{{1,6}}\s*{_WORDS}\s*[-.:#]?\s*{_NUM}\b", re.I | re.M)
_MD_BOLD_RE = re.compile(rf"^\s*\*\*\s*{_WORDS}\s*[-.:#]?\s*{_NUM}\b", re.I | re.M)
_CODE_RE = re.compile(rf"^\s*#\s*{_WORDS}\s*[-.:#]?\s*{_NUM}\b", re.I)


def _normalise_id(raw: str) -> str:
    raw = raw.strip().lower()
    match = re.fullmatch(r"(\d+)([a-z]?)", raw)
    if not match:
        return "q" + re.sub(r"[^a-z0-9]", "", raw)
    return f"q{match.group(1)}{match.group(2)}"


def _marker(cell: dict) -> tuple[str, str] | None:
    for tag in cell.get("tags") or []:
        match = _TAG_RE.match(str(tag).strip())
        if match:
            return _normalise_id(match.group(1)), "tag"
    if cell["cell_type"] == "markdown":
        match = _MD_RE.search(cell["source"]) or _MD_BOLD_RE.search(cell["source"])
        if match:
            return _normalise_id(match.group(1)), "markdown"
    else:
        first = next((ln for ln in cell["source"].splitlines() if ln.strip()), "")
        match = _CODE_RE.match(first)
        if match:
            return _normalise_id(match.group(1)), "comment"
    return None


def detect(cells: list[dict], mode: str = "auto", custom: list[dict] | None = None) -> dict:
    if mode == "none":
        ids = ["_all"] if cells else []
        return {
            "section_of": {cell["index"]: "_all" for cell in cells},
            "sections": {sid: {"found_by": "none", "cells": [c["index"] for c in cells]} for sid in ids},
            "order": ids,
            "notes": [],
        }

    if mode == "custom" and custom:
        return _detect_custom(cells, custom)

    # id -> (start position, found_by)
    marks: dict[str, tuple[int, str]] = {}
    notes: list[dict] = []
    for pos, cell in enumerate(cells):
        marker = _marker(cell)
        if marker is None:
            continue
        sid, found_by = marker
        if sid in marks:
            notes.append({"code": "duplicate_section_marker", "detail": sid})
            continue
        marks[sid] = (pos, found_by)

    if not marks:
        return {
            "section_of": {cell["index"]: "_preamble" for cell in cells},
            "sections": {"_preamble": {"found_by": "none", "cells": [c["index"] for c in cells]}},
            "order": ["_preamble"],
            "notes": notes + [{"code": "no_sections_found", "detail": ""}],
        }

    ordered = sorted(marks.items(), key=lambda item: item[1][0])
    sections: dict[str, dict] = {}
    section_of: dict[int, str] = {}
    for i, (sid, (start, found_by)) in enumerate(ordered):
        end = ordered[i + 1][1][0] if i + 1 < len(ordered) else len(cells)
        span = cells[start:end]
        sections[sid] = {"found_by": found_by, "cells": [c["index"] for c in span]}
        for cell in span:
            section_of[cell["index"]] = sid
    for cell in cells[: ordered[0][1][0]]:
        section_of[cell["index"]] = "_preamble"
    sections["_preamble"] = {
        "found_by": "implicit",
        "cells": [c["index"] for c in cells[: ordered[0][1][0]]],
    }
    order = ["_preamble"] + [sid for sid, _ in ordered]
    return {"section_of": section_of, "sections": sections, "order": order, "notes": notes}


def _detect_custom(cells: list[dict], custom: list[dict]) -> dict:
    compiled = []
    for entry in custom:
        sid = _normalise_id(str(entry.get("id", "")))
        regex = entry.get("heading_regex")
        tag = entry.get("tag")
        compiled.append((sid, re.compile(regex, re.I | re.M) if regex else None, tag))
    marks: dict[str, tuple[int, str]] = {}
    for pos, cell in enumerate(cells):
        for sid, regex, tag in compiled:
            if sid in marks:
                continue
            hit = False
            if tag and tag in (cell.get("tags") or []):
                hit = True
            elif regex and regex.search(cell["source"]):
                hit = True
            if hit:
                marks[sid] = (pos, "custom")
                break
    ordered = sorted(marks.items(), key=lambda item: item[1][0])
    sections: dict[str, dict] = {}
    section_of: dict[int, str] = {}
    for i, (sid, (start, found_by)) in enumerate(ordered):
        end = ordered[i + 1][1][0] if i + 1 < len(ordered) else len(cells)
        sections[sid] = {"found_by": found_by, "cells": [cells[p]["index"] for p in range(start, end)]}
        for p in range(start, end):
            section_of[cells[p]["index"]] = sid
    for p in range(ordered[0][1][0] if ordered else len(cells)):
        section_of[cells[p]["index"]] = "_preamble"
    if not ordered:
        sections["_preamble"] = {"found_by": "none", "cells": [c["index"] for c in cells]}
    return {"section_of": section_of, "sections": sections,
            "order": list(sections), "notes": []}
