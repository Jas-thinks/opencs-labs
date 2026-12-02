"""Environment scrubbing, input(), network blocking, matplotlib snapshots, and
the IPython shim used inside the student process."""

from __future__ import annotations

import builtins
import io
import os
import random
import sys


class NetworkDisabledError(OSError):
    pass


class StdinNotAvailableError(RuntimeError):
    pass


class DeadlineExceeded(BaseException):
    pass


def scrub_environment(home: str) -> None:
    keep = {"PATH": "/usr/bin:/bin"}
    os.environ.clear()
    os.environ.update(keep)
    os.environ.update({
        "HOME": home,
        "TMPDIR": "/tmp",
        "MPLBACKEND": "Agg",
        "PYTHONHASHSEED": "0",
        "PYTHONDONTWRITEBYTECODE": "1",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_MAX_THREADS": "1",
        "TZ": "UTC",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    })


def seed_all(seed: int) -> None:
    random.seed(seed)
    try:
        import numpy as np

        np.random.seed(seed)
    except Exception:  # noqa: BLE001
        pass


def install_resolver(run_dir: str) -> None:
    """Map a missing file path to its dataset by basename (§6.8, simplified).

    Handles Colab/Windows/absolute paths and URLs. Writes are never remapped
    (only a failed open is retried against the dataset symlinks in ``run/``).
    """
    import builtins
    import os

    real_open = builtins.open
    real_exists = os.path.exists

    def _candidate(path) -> str | None:
        text = str(path).replace("\\", "/")
        if "://" in text:
            text = text.rsplit("/", 1)[-1]
        base = os.path.basename(text)
        if not base:
            return None
        for candidate in (os.path.join(run_dir, base), os.path.join(os.getcwd(), base)):
            if real_exists(candidate):
                return candidate
        lowered = base.casefold()
        try:
            for name in os.listdir(run_dir):
                if name.casefold() == lowered:
                    return os.path.join(run_dir, name)
        except OSError:
            return None
        return None

    def _open(file, *args, **kwargs):
        try:
            return real_open(file, *args, **kwargs)
        except FileNotFoundError:
            if isinstance(file, (str, os.PathLike)):
                mapped = _candidate(file)
                if mapped:
                    return real_open(mapped, *args, **kwargs)
            raise

    builtins.open = _open
    real_exists = os.path.exists

    def _exists(path):
        if real_exists(path):
            return True
        if isinstance(path, (str, os.PathLike)):
            mapped = _candidate(path)
            return bool(mapped)
        return False

    os.path.exists = _exists
    os.path.isfile = _exists


def install_input(inputs: list[str]) -> None:
    queue = list(inputs)

    def _input(prompt: str = "") -> str:
        if prompt:
            sys.stdout.write(str(prompt))
        if not queue:
            raise StdinNotAvailableError(
                "input() can't be used during grading; set the value in code")
        return queue.pop(0)

    builtins.input = _input
    try:
        sys.stdin = open(os.devnull, "r", encoding="utf-8")
    except OSError:
        pass


def block_network() -> None:
    import socket

    def _blocked(*_args, **_kwargs):
        raise NetworkDisabledError(
            "Internet access isn't available during grading. "
            "Load course data from its dataset path.")

    socket.socket.connect = _blocked  # type: ignore[assignment]
    socket.create_connection = _blocked  # type: ignore[assignment]
    socket.getaddrinfo = _blocked  # type: ignore[assignment]


class FigureRecorder:
    def __init__(self) -> None:
        self.summaries: list[dict] = []

    def snap(self, fig) -> None:
        try:
            from autograde.exporters import figure_summary

            self.summaries.append(figure_summary(fig))
        except Exception:  # noqa: BLE001
            pass

    def snap_open(self) -> None:
        try:
            import matplotlib.pyplot as plt

            for num in list(plt.get_fignums()):
                self.snap(plt.figure(num))
        except Exception:  # noqa: BLE001
            pass

    def take(self) -> list[dict]:
        out = self.summaries
        self.summaries = []
        return out


def install_matplotlib(recorder: FigureRecorder) -> None:
    try:
        import matplotlib

        matplotlib.use("Agg", force=True)
        import matplotlib.pyplot as plt
        from matplotlib.figure import Figure
    except Exception:  # noqa: BLE001
        return
    original_show = plt.show
    original_close = plt.close
    original_savefig = Figure.savefig

    def _show(*args, **kwargs):
        recorder.snap_open()
        return None

    def _close(fig=None, *args, **kwargs):
        if fig is not None:
            recorder.snap(fig)
        else:
            recorder.snap_open()
        return original_close(fig, *args, **kwargs)

    def _savefig(self, *args, **kwargs):
        recorder.snap(self)
        return original_savefig(self, *args, **kwargs)

    plt.show = _show
    plt.close = _close
    Figure.savefig = _savefig


class DisplayRecorder:
    def __init__(self) -> None:
        self.parts: list[str] = []

    def display(self, *objects, **_kwargs) -> None:
        for obj in objects:
            try:
                text = obj.to_string(max_rows=60) if hasattr(obj, "to_string") else repr(obj)
            except Exception:  # noqa: BLE001
                text = repr(obj)
            self.parts.append(str(text) + "\n")

    def take(self) -> str:
        text = "".join(self.parts)
        self.parts = []
        return text


class _IPythonShim:
    def run_line_magic(self, *_args, **_kwargs):
        return None

    def run_cell_magic(self, *_args, **_kwargs):
        return None

    def system(self, *_args, **_kwargs):
        return None

    def magic(self, *_args, **_kwargs):
        return None


def install_ipython_shim(namespace: dict, display: DisplayRecorder) -> None:
    shim = _IPythonShim()
    namespace["get_ipython"] = lambda: shim
    namespace["display"] = display.display
    try:
        import IPython.display as ipydisplay

        ipydisplay.display = display.display
    except Exception:  # noqa: BLE001
        pass


class CappedWriter(io.TextIOBase):
    def __init__(self, limit: int = 64 * 1024) -> None:
        self._buf: list[str] = []
        self._size = 0
        self._limit = limit
        self._truncated = False

    def write(self, text: str) -> int:
        if not text:
            return 0
        if self._size < self._limit:
            room = self._limit - self._size
            chunk = text[:room]
            self._buf.append(chunk)
            self._size += len(chunk)
            if len(text) > room:
                self._truncated = True
        else:
            self._truncated = True
        return len(text)

    def flush(self) -> None:
        return None

    def getvalue(self) -> str:
        value = "".join(self._buf)
        if self._truncated:
            value += "\n…truncated"
        return value
