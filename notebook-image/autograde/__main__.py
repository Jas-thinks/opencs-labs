"""Entry point: ``python -I -c BOOTSTRAP <runner_dir> <mode> <staging>``."""

from __future__ import annotations

import sys
import traceback

from autograde import judge
from autograde.result import fallback_error, open_private_fd, write_result


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write("usage: autograde <grade|reference|probe> <staging>\n")
        return 2
    mode, staging = argv[0], argv[1]
    fd = open_private_fd()
    try:
        payload = judge.run(mode, staging)
    except Exception as exc:  # noqa: BLE001 - always emit a parsable result
        payload = fallback_error(f"{type(exc).__name__}: {exc}")
        sys.stderr.write(traceback.format_exc())
    write_result(fd, payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
