#!/usr/bin/env python3
"""Fetch a pinned Pyodide distribution for self-hosting under ``/pyodide/``.

The in-browser runtime (frontend/src/runtime) loads Pyodide from the same
origin so lessons work behind the edge without third-party requests. This
script downloads the core runtime plus the wheel closure for the packages the
curriculum needs, verifies every wheel against the sha256 in
``pyodide-lock.json``, and rewrites the lock file so it only lists what was
actually downloaded (Pyodide resolves packages from the lock file).

Usage:
    python scripts/fetch_pyodide.py                     # -> frontend/public/pyodide
    python scripts/fetch_pyodide.py --dest DIR --extra   # include scipy/sklearn/statsmodels

The output directory is gitignored; CI and ``deploy.sh release`` call this.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

VERSION = "314.0.8"
NPM_BASE = f"https://cdn.jsdelivr.net/npm/pyodide@{VERSION}/"
FULL_BASE = f"https://cdn.jsdelivr.net/pyodide/v{VERSION}/full/"
CORE_FILES = ["pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip"]

# Packages used by book chapters 2-12 (numpy, pandas, matplotlib, time zones).
CORE_PACKAGES = ["numpy", "pandas", "matplotlib", "tzdata"]
# Chapter 13 (modelling libraries) — optional because it adds ~25 MB.
EXTRA_PACKAGES = ["scipy", "statsmodels", "scikit-learn", "patsy"]

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = REPO_ROOT / "frontend" / "public" / "pyodide"


def fetch(url: str, attempts: int = 4) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "opencs-fetch-pyodide"})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(req, timeout=120) as response:
                return response.read()
        except OSError as exc:  # URLError, connection resets, timeouts
            if attempt == attempts:
                raise SystemExit(f"failed to fetch {url}: {exc}") from exc
            time.sleep(2 * attempt)
    raise AssertionError("unreachable")


def closure(lock: dict, roots: list[str]) -> list[str]:
    packages = lock["packages"]
    seen: set[str] = set()
    stack = [r.lower() for r in roots]
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        if name not in packages:
            raise SystemExit(f"package {name!r} is not in pyodide-lock.json")
        seen.add(name)
        stack.extend(dep.lower() for dep in packages[name].get("depends", []))
    return sorted(seen)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument("--extra", action="store_true", help="also fetch scipy/statsmodels/scikit-learn")
    args = parser.parse_args()
    dest: Path = args.dest
    dest.mkdir(parents=True, exist_ok=True)

    stamp = dest / ".version"
    wanted = f"{VERSION} extra={args.extra} tzdata"
    if stamp.exists() and stamp.read_text().strip() == wanted:
        print(f"pyodide {VERSION} already present in {dest}")
        return 0

    for name in CORE_FILES:
        target = dest / name
        if not target.exists():
            print(f"  core  {name}")
            target.write_bytes(fetch(NPM_BASE + name))

    lock = json.loads(fetch(FULL_BASE + "pyodide-lock.json"))
    roots = CORE_PACKAGES + (EXTRA_PACKAGES if args.extra else [])
    names = closure(lock, roots)
    kept: dict[str, dict] = {}
    for name in names:
        meta = lock["packages"][name]
        target = dest / meta["file_name"]
        if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != meta["sha256"]:
            print(f"  wheel {meta['file_name']}")
            data = fetch(FULL_BASE + meta["file_name"])
            digest = hashlib.sha256(data).hexdigest()
            if digest != meta["sha256"]:
                raise SystemExit(f"sha256 mismatch for {meta['file_name']}")
            target.write_bytes(data)
        kept[name] = meta
    lock["packages"] = kept
    (dest / "pyodide-lock.json").write_text(json.dumps(lock))
    stamp.write_text(wanted + "\n")
    total = sum(p.stat().st_size for p in dest.iterdir() if p.is_file())
    print(f"pyodide {VERSION}: {len(kept)} packages, {total / 1e6:.1f} MB in {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
