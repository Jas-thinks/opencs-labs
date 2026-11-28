#!/usr/bin/env python3
"""Add the YAML indentation indicator to literal blocks whose first line is indented.

`text: |` followed by "  state  year" (a DataFrame header) is invalid YAML: the
block's indentation is taken from its first line. This rewrites such headers
to `|2` (content is indented two spaces relative to the key). Idempotent.

Usage: python scripts/fix_yaml_blocks.py content/lessons/*.yaml
"""
import re
import sys

HEADER = re.compile(r"^(\s*)(- )?([A-Za-z_]+): ([|>])([+-]?)\s*$")

for path in sys.argv[1:]:
    lines = open(path).read().split("\n")
    changed = 0
    for i, line in enumerate(lines[:-1]):
        m = HEADER.match(line)
        if not m:
            continue
        key_indent = len(m.group(1)) + (2 if m.group(2) else 0)
        j = i + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        if j >= len(lines):
            continue
        first = lines[j]
        indent = len(first) - len(first.lstrip())
        if indent > key_indent + 2:
            # Is it more indented than the following content lines? Then it needs the indicator.
            rest = [len(l) - len(l.lstrip()) for l in lines[j + 1 : j + 200] if l.strip()]
            body = [x for x in rest if x > key_indent]
            if body and min(body) < indent:
                lines[i] = f"{m.group(1)}{m.group(2) or ''}{m.group(3)}: {m.group(4)}{min(body) - key_indent}{m.group(5)}"
                changed += 1
    if changed:
        open(path, "w").write("\n".join(lines))
        print(f"{path}: fixed {changed} block header(s)")
