"""Run the autograde judge in a sandbox and parse its result line."""

from __future__ import annotations

import json
import os
import resource
import shutil
import subprocess
from pathlib import Path

from app.core.config import settings
from app.core.errors import UpstreamUnavailable

RESULT_MARKER = "###OPENCE_AUTOGRADE###"
BOOTSTRAP = (
    "import sys; sys.path.insert(0, sys.argv[1]); "
    "from autograde.__main__ import main; raise SystemExit(main(sys.argv[2:]))"
)


def _limits(memory_mb: int, total_timeout: int):
    def _apply():
        os.setsid()
        # Scientific wheels (OpenBLAS) reserve large *virtual* mappings, and
        # RLIMIT_DATA blocks the mmap that pandas/pyarrow need. The container
        # cgroup (512 MiB) is the real memory cap, so keep only a generous
        # address-space floor and let the cgroup OOM-kill runaway jobs.
        mem = max(2048, memory_mb) * 1024 * 1024
        for limit, value in (
            (resource.RLIMIT_AS, mem),
            (resource.RLIMIT_CPU, total_timeout + 20),
            (resource.RLIMIT_FSIZE, 64 * 1024 * 1024),
            (resource.RLIMIT_NOFILE, 256),
            (resource.RLIMIT_CORE, 0),
        ):
            try:
                soft, hard = resource.getrlimit(limit)
                resource.setrlimit(limit, (value, value if hard == resource.RLIM_INFINITY else min(value, hard)))
            except (ValueError, OSError):
                pass
        # Deliberately no RLIMIT_NPROC: the limit is per real UID across the
        # whole host, and every lab container runs as the same `student` user,
        # so any low value makes the judge's fork() fail with EAGAIN. A fork
        # bomb is bounded by the container's cgroup pids limit instead.

    return _apply


class AutogradeSandbox:
    name = "local"

    def available(self) -> bool:
        return True

    def command(self, staging: str, mode: str) -> list[str]:
        return [settings.autograde_python_bin, "-I", "-c", BOOTSTRAP,
                settings.autograde_runner_dir, mode, staging]

    def popen_kwargs(self, spec: dict) -> dict:
        return {}

    def run(self, staging: str, mode: str, spec: dict) -> tuple[str, str, int]:
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(Path(staging) / "home"),
            "TMPDIR": "/tmp",
            "MPLBACKEND": "Agg",
            "PYTHONHASHSEED": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        timeout = float(spec.get("runtime", {}).get("total_timeout_s", 120)) + 90
        try:
            proc = subprocess.run(
                self.command(staging, mode),
                cwd=staging,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                **self.popen_kwargs(spec),
            )
        except subprocess.TimeoutExpired as exc:
            return "", f"sandbox timeout: {exc}", 124
        return proc.stdout, proc.stderr, proc.returncode


class RlimitSandbox(AutogradeSandbox):
    name = "rlimit"

    def popen_kwargs(self, spec: dict) -> dict:
        memory = min(int(spec.get("runtime", {}).get("memory_mb", 384)),
                     settings.autograde_max_memory_mb)
        total = int(spec.get("runtime", {}).get("total_timeout_s", 120))
        return {"preexec_fn": _limits(memory, total)}


class BwrapSandbox(AutogradeSandbox):
    name = "bwrap"

    def available(self) -> bool:
        return shutil.which("bwrap") is not None

    def command(self, staging: str, mode: str) -> list[str]:
        python = settings.autograde_python_bin
        runner = settings.autograde_runner_dir
        return [
            "bwrap", "--unshare-all", "--die-with-parent", "--new-session",
            "--ro-bind", "/usr", "/usr",
            "--ro-bind", "/lib", "/lib",
            "--ro-bind", "/lib64", "/lib64",
            "--ro-bind", "/bin", "/bin",
            "--ro-bind", runner, runner,
            "--bind", staging, "/work",
            "--tmpfs", "/tmp",
            "--proc", "/proc", "--dev", "/dev",
            "--chdir", "/work",
            "--clearenv",
            "--setenv", "PATH", "/usr/bin:/bin",
            "--setenv", "HOME", "/work/home",
            "--setenv", "TMPDIR", "/tmp",
            "--setenv", "MPLBACKEND", "Agg",
            "--setenv", "PYTHONHASHSEED", "0",
            "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
            python, "-I", "-c", BOOTSTRAP, runner, mode, "/work",
        ]


class DockerSandbox(AutogradeSandbox):
    name = "docker"

    def available(self) -> bool:
        return shutil.which("docker") is not None

    def run(self, staging: str, mode: str, spec: dict) -> tuple[str, str, int]:
        raise UpstreamUnavailable(
            "OPENCE_AUTOGRADE_SANDBOX=docker is not enabled in this build; "
            "use rlimit or bwrap on the lab cluster")


def get_sandbox() -> AutogradeSandbox:
    choice = settings.effective_grader
    if choice == "bwrap":
        sandbox: AutogradeSandbox = BwrapSandbox()
        if sandbox.available():
            return sandbox
    if choice in ("rlimit", "local"):
        return RlimitSandbox() if choice == "rlimit" else AutogradeSandbox()
    if choice == "docker":
        sandbox = DockerSandbox()
        if sandbox.available():
            return sandbox
    return RlimitSandbox()


def parse_result(stdout: str) -> dict | None:
    for line in reversed(stdout.splitlines()):
        if line.startswith(RESULT_MARKER):
            try:
                return json.loads(line[len(RESULT_MARKER):])
            except json.JSONDecodeError:
                return None
    return None
