#!/usr/bin/env python3
"""Start a real Jupyter kernel and execute pandas/matplotlib.

Run with the notebook venv, on a Hub shard:

    ~/opencs/nb-venv/bin/python scripts/check_kernel_runtime.py

Prints one JSON line and exits non-zero on failure. Used by deploy.sh verify.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import time

CODE = (
    "import sys, numpy, pandas, matplotlib\n"
    "matplotlib.use('Agg')\n"
    "import matplotlib.pyplot as plt\n"
    "print('KERNEL_OK', sys.version.split()[0], numpy.__version__, pandas.__version__, matplotlib.__version__)\n"
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kernel", default="python3")
    parser.add_argument("--cwd", default="")
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args()

    cwd = args.cwd or os.path.join(os.path.expanduser("~"), ".cache", "opencs-kernel-check")
    os.makedirs(cwd, exist_ok=True)
    started = time.time()
    result: dict = {"ok": False, "kernel": args.kernel, "cwd": cwd, "output": "", "error": None}
    km = None
    try:
        from jupyter_client.manager import start_new_kernel

        km, kc = start_new_kernel(kernel_name=args.kernel, cwd=cwd)
        kc.wait_for_ready(timeout=args.timeout)
        kc.execute(CODE)
        stream: list[str] = []
        error = None
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            try:
                message = kc.get_iopub_msg(timeout=5)
            except queue.Empty:
                break
            kind = message["msg_type"]
            if kind == "stream":
                stream.append(message["content"]["text"])
            elif kind == "error":
                error = f"{message['content'].get('ename')}: {message['content'].get('evalue')}"
                break
            elif kind == "status" and message["content"].get("execution_state") == "idle":
                break
        output = "".join(stream).strip()
        result["output"] = output
        result["error"] = error
        result["ok"] = error is None and "KERNEL_OK" in output
    except Exception as exc:  # noqa: BLE001 - report, never traceback-only
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        result["duration_s"] = round(time.time() - started, 2)
        if km is not None:
            try:
                km.shutdown_kernel(now=True)
            except Exception:  # noqa: BLE001
                pass
    print(json.dumps(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
