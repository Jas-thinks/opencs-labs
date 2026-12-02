"""Build the per-run staging directory and resolve dataset files."""

from __future__ import annotations

import json
import os
import shutil
import zipfile
from pathlib import Path

from app.core.config import settings


def dataset_files(spec: dict) -> list[str]:
    serving = settings.serving_dir
    root = Path(serving)
    found: list[str] = []
    for slug in spec.get("datasets") or []:
        base = root / slug
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file() and path.suffix.lower() in (
                ".csv", ".tsv", ".json", ".parquet", ".feather", ".xlsx", ".txt", ".gz",
            ):
                found.append(str(path))
    return found


def build_staging(staging: Path, document: dict, compiled: dict,
                  reference_zip: bytes | None = None) -> None:
    if staging.exists():
        shutil.rmtree(staging)
    (staging / "run").mkdir(parents=True)
    (staging / "home").mkdir(parents=True)
    for sub in ("values", "sections", "calls", "figures", "stdout"):
        (staging / "out" / sub).mkdir(parents=True, exist_ok=True)

    (staging / "submission.ipynb").write_text(
        json.dumps(document), encoding="utf-8")
    (staging / "spec.json").write_text(
        json.dumps(compiled, default=str), encoding="utf-8")

    if reference_zip:
        with zipfile.ZipFile(__import__("io").BytesIO(reference_zip)) as archive:
            archive.extractall(staging / "reference")

    files = dataset_files(compiled)
    by_name: dict[str, list[str]] = {}
    for path in files:
        by_name.setdefault(os.path.basename(path).casefold(), []).append(path)
    for name, paths in by_name.items():
        if len(paths) == 1:
            target = staging / "run" / os.path.basename(paths[0])
            if not target.exists():
                try:
                    target.symlink_to(paths[0])
                except OSError:
                    shutil.copyfile(paths[0], target)
