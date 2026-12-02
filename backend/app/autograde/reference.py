"""Reference bundles: build, store in the DB, and materialise at grading time."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

from sqlalchemy import select

from app.autograde.models import AutogradeBlob
from app.core.config import settings
from app.core.errors import Conflict


def pack_directory(directory: Path) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(directory).as_posix())
    return buffer.getvalue()


def store_reference(db, directory: Path) -> str:
    data = pack_directory(directory)
    if len(data) > settings.autograde_reference_max_bytes:
        raise Conflict("REFERENCE_TOO_LARGE", "The reference bundle is too large")
    sha = hashlib.sha256(data).hexdigest()
    if db.get(AutogradeBlob, sha) is None:
        db.add(AutogradeBlob(sha256=sha, size_bytes=len(data), content=data))
    return sha


def load_reference(db, sha: str | None) -> bytes | None:
    if not sha:
        return None
    blob = db.get(AutogradeBlob, sha)
    if blob is None:
        blob = db.scalar(select(AutogradeBlob).where(AutogradeBlob.sha256 == sha))
    return blob.content if blob is not None else None
