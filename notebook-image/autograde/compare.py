"""Value comparison rules (§8) and export loading."""

from __future__ import annotations

import json
import math
import os

MISSING = object()


def _decode(tag):
    if tag is None:
        return None
    kind = tag.get("t")
    value = tag.get("v")
    if kind == "none":
        return None
    if kind == "bool":
        return bool(value)
    if kind == "int":
        return int(value)
    if kind == "float":
        if value == "nan":
            return float("nan")
        if value == "inf":
            return float("inf")
        if value == "-inf":
            return float("-inf")
        return float(value)
    if kind == "complex":
        return complex(value[0], value[1])
    if kind == "str":
        return str(value)
    if kind in ("list", "tuple", "set"):
        items = [_decode(item) for item in (value or [])]
        if kind == "set":
            return set(items)
        return tuple(items) if kind == "tuple" else items
    if kind == "dict":
        return {_hashable(_decode(pair[0])): _decode(pair[1]) for pair in (value or [])}
    if kind in ("datetime", "date", "time", "timedelta"):
        return value
    return value


def _hashable(value):
    try:
        hash(value)
        return value
    except TypeError:
        return json.dumps(value, sort_keys=True, default=str)


def load_export(out_dir: str, meta: dict):
    status = meta.get("status")
    if status != "ok":
        return MISSING
    kind = meta.get("kind")
    path = os.path.join(out_dir, meta.get("file", ""))
    try:
        if kind == "json":
            with open(path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            return _decode(payload.get("value"))
        if kind == "npy":
            import numpy as np

            return np.load(path, allow_pickle=False)
        if kind == "arrow":
            import pyarrow.ipc as ipc

            table = ipc.open_file(path).read_all()
            return table.to_pandas()
    except Exception:  # noqa: BLE001
        return MISSING
    return MISSING


def _type_name(value) -> str:
    if value is MISSING:
        return "missing"
    cls = type(value)
    return cls.__name__


def _module(value) -> str:
    return type(value).__module__.split(".")[0]


def _is_pandas(value) -> bool:
    return _module(value) == "pandas"


def _is_numpy(value) -> bool:
    return _module(value) == "numpy"


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _close(a, b, rtol: float, atol: float, nan_equal: bool) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) and math.isnan(b):
            return nan_equal
    return math.isclose(a, b, rel_tol=rtol, abs_tol=atol)


def compare(expected, got, opts: dict | None = None) -> tuple[str, str | None, dict | None]:
    """Return (outcome, message, diff). outcome is passed|failed|unsupported."""
    opts = opts or {}
    if got is MISSING:
        return "missing", "the value could not be exported", None
    if expected is MISSING:
        return "unsupported", "the solution's value could not be exported", None

    rtol = float(opts.get("rtol", 1e-6))
    atol = float(opts.get("atol", 1e-9))
    nan_equal = bool(opts.get("nan_equal", True))

    if _is_pandas(expected) or _is_pandas(got):
        import pandas as pd

        if opts.get("coerce", True):
            expected, got = _coerce(expected, got, opts, pd)
        if isinstance(expected, pd.DataFrame) and isinstance(got, pd.DataFrame):
            return _compare_frames(expected, got, opts, pd)
        if isinstance(expected, pd.Series) and isinstance(got, pd.Series):
            return _compare_series(expected, got, opts, pd)
        if isinstance(expected, pd.DataFrame) and isinstance(got, pd.Series):
            if got.shape[0] == expected.shape[0]:
                return "failed", f"expected DataFrame, got Series ({len(got)} rows)", None
            return "failed", "expected DataFrame, got Series", None

    if _is_numpy(expected) and _is_numpy(got):
        import numpy as np

        if expected.shape != got.shape:
            return "failed", f"shape differs: expected {expected.shape}, got {got.shape}", None
        if expected.dtype.kind in "fc" or got.dtype.kind in "fc":
            ok = np.allclose(expected, got, rtol=rtol, atol=atol, equal_nan=nan_equal)
        else:
            ok = bool(np.array_equal(expected, got))
        if not ok:
            idx = int(np.argmax(expected != got)) if expected.size else 0
            return "failed", "arrays differ", {
                "expected": str(expected.ravel()[idx]) if expected.size else "",
                "got": str(got.ravel()[idx]) if got.size else "",
            }
        return "passed", None, None

    if isinstance(expected, bool) or isinstance(got, bool):
        if type(expected) is type(got) and expected == got:
            return "passed", None, None
        return "failed", f"expected {_type_name(expected)}, got {_type_name(got)}", {
            "expected": expected, "got": got}

    if _is_number(expected):
        if not _is_number(got):
            return "failed", f"expected a number, got {_type_name(got)}", {"expected": expected, "got": got}
        if _close(float(expected), float(got), rtol, atol, nan_equal):
            return "passed", None, None
        return "failed", "values differ", {"expected": expected, "got": got}

    if isinstance(expected, str):
        if not isinstance(got, str):
            return "failed", f"expected str, got {_type_name(got)}", {"expected": expected, "got": got}
        a, b = expected, got
        if opts.get("strip"):
            a, b = a.strip(), b.strip()
        if opts.get("casefold"):
            a, b = a.casefold(), b.casefold()
        if opts.get("normalize_ws"):
            a, b = " ".join(a.split()), " ".join(b.split())
        return ("passed", None, None) if a == b else ("failed", "strings differ", {"expected": expected, "got": got})

    if expected is None:
        return ("passed", None, None) if got is None else ("failed", f"expected None, got {_type_name(got)}", None)

    if isinstance(expected, (list, tuple)):
        if not isinstance(got, (list, tuple)):
            return "failed", f"expected sequence, got {_type_name(got)}", {"expected": expected, "got": got}
        if len(expected) != len(got):
            return "failed", f"length differs: expected {len(expected)}, got {len(got)}", None
        if opts.get("ignore_order"):
            try:
                if sorted(expected, key=str) == sorted(got, key=str):
                    return "passed", None, None
            except Exception:  # noqa: BLE001
                pass
        for i, (a, b) in enumerate(zip(expected, got)):
            outcome, message, diff = compare(a, b, opts)
            if outcome != "passed":
                return outcome, f"item {i}: {message or 'differs'}", diff
        return "passed", None, None

    if isinstance(expected, dict):
        if not isinstance(got, dict):
            return "failed", f"expected dict, got {_type_name(got)}", None
        if not opts.get("ignore_extra_keys") and set(expected) != set(got):
            return "failed", "keys differ", {
                "missing": sorted(map(str, set(expected) - set(got))),
                "extra": sorted(map(str, set(got) - set(expected))),
            }
        for key in expected:
            if key not in got:
                return "failed", f"missing key {key!r}", None
            outcome, message, diff = compare(expected[key], got[key], opts)
            if outcome != "passed":
                return outcome, f"key {key!r}: {message or 'differs'}", diff
        return "passed", None, None

    if isinstance(expected, set):
        if not isinstance(got, (set, frozenset)) or expected != set(got):
            return "failed", "sets differ", None
        return "passed", None, None

    if expected == got:
        return "passed", None, None
    return "failed", f"expected {_type_name(expected)}, got {_type_name(got)}", {
        "expected": repr(expected)[:200], "got": repr(got)[:200]}


def _coerce(expected, got, opts, pd):
    if opts.get("coerce", True):
        if isinstance(expected, pd.DataFrame) and isinstance(got, dict):
            try:
                return expected, pd.DataFrame(got)
            except Exception:  # noqa: BLE001
                return expected, got
        if isinstance(expected, pd.Series):
            if isinstance(got, pd.DataFrame) and got.shape[1] == 1:
                return expected, got.iloc[:, 0]
            if isinstance(got, (list, tuple)) or _is_numpy(got):
                try:
                    return expected, pd.Series(list(got))
                except Exception:  # noqa: BLE001
                    return expected, got
    return expected, got


def _compare_frames(expected, got, opts, pd) -> tuple[str, str | None, dict | None]:
    rtol = float(opts.get("rtol", 1e-6))
    atol = float(opts.get("atol", 1e-9))
    if opts.get("shape_only"):
        if expected.shape == got.shape:
            return "passed", None, None
        return "failed", f"shape differs: expected {expected.shape}, got {got.shape}", None
    columns = opts.get("columns")
    if columns:
        expected = expected[[c for c in columns if c in expected.columns]]
        got = got[[c for c in columns if c in got.columns]]
    if opts.get("ignore_row_order") and len(expected) == len(got):
        try:
            expected = expected.sort_values(by=list(expected.columns), key=lambda s: s.astype(str))
            got = got.sort_values(by=list(got.columns), key=lambda s: s.astype(str))
        except Exception:  # noqa: BLE001
            pass
    if opts.get("ignore_index"):
        expected = expected.reset_index(drop=True)
        got = got.reset_index(drop=True)
    try:
        pd.testing.assert_frame_equal(
            expected, got, check_dtype=bool(opts.get("check_dtype", False)),
            check_like=True, check_exact=False, rtol=rtol, atol=atol,
            check_index_type=False, check_column_type=False, check_freq=False,
        )
        return "passed", None, None
    except AssertionError as exc:
        message = str(exc).strip().splitlines()[0][:300] if str(exc).strip() else "DataFrames differ"
        diff = {
            "shape": [list(expected.shape), list(got.shape)],
            "missing_columns": [str(c) for c in expected.columns if c not in got.columns],
            "extra_columns": [str(c) for c in got.columns if c not in expected.columns],
            "head_expected": expected.head(5).to_dict(orient="split"),
            "head_got": got.head(5).to_dict(orient="split"),
        }
        return "failed", message, diff
    except Exception as exc:  # noqa: BLE001
        return "failed", str(exc)[:300], None


def _compare_series(expected, got, opts, pd) -> tuple[str, str | None, dict | None]:
    rtol = float(opts.get("rtol", 1e-6))
    atol = float(opts.get("atol", 1e-9))
    if opts.get("ignore_index"):
        expected = expected.reset_index(drop=True)
        got = got.reset_index(drop=True)
    try:
        pd.testing.assert_series_equal(
            expected, got, check_dtype=bool(opts.get("check_dtype", False)),
            check_names=False, check_exact=False, rtol=rtol, atol=atol,
            check_index_type=False, check_categorical=False,
        )
        return "passed", None, None
    except AssertionError as exc:
        message = str(exc).strip().splitlines()[0][:300] if str(exc).strip() else "Series differ"
        return "failed", message, None
    except Exception as exc:  # noqa: BLE001
        return "failed", str(exc)[:300], None
