"""Result-line writing.

The judge duplicates fd 1 before redirecting the student's output elsewhere, so
the marker can never be forged by notebook code.
"""

from __future__ import annotations

import json
import os
import sys

from autograde import RESULT_MARKER, RUNNER_VERSION


def open_private_fd() -> int:
    """Dup stdout, then point stdout/stderr at stderr so student noise cannot
    interleave with the result line."""
    private = os.dup(1)
    os.dup2(2, 1)
    return private


def write_result(fd: int, payload: dict) -> None:
    payload.setdefault("runner_version", RUNNER_VERSION)
    line = RESULT_MARKER + json.dumps(payload, separators=(",", ":"), default=str) + "\n"
    data = line.encode("utf-8", "replace")
    while data:
        written = os.write(fd, data)
        data = data[written:]


def fallback_error(message: str) -> dict:
    return {
        "status": "runner_error",
        "duration_s": 0.0,
        "cells": [],
        "sections": {},
        "checks": [],
        "notes": [{"code": "runner_error", "detail": message}],
        "process": {"exit": "died"},
    }
