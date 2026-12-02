"""Safe value export from the student process.

Only JSON, ``.npy`` (``allow_pickle=False``) and Arrow IPC bytes cross the
process boundary. The judge never imports student objects.
"""

from __future__ import annotations

import datetime as dt
import decimal
import fractions
import json
import math
import os

MAX_JSON_LEAVES = 100_000
MAX_DEPTH = 20
MAX_BYTES = 25 * 1024 * 1024


def _save_json(out_dir: str, name: str, payload) -> str:
    path = os.path.join(out_dir, f"{name}.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
    return f"{name}.json"


def _tag(value, depth: int = 0) -> dict | None:
    """Return a tagged JSON representation or None when unsupported."""
    if depth > MAX_DEPTH:
        raise ValueError("depth")
    if value is None:
        return {"t": "none"}
    if isinstance(value, bool):
        return {"t": "bool", "v": value}
    if isinstance(value, int):
        return {"t": "int", "v": value if abs(value) < 2**63 else str(value)}
    if isinstance(value, float):
        if math.isnan(value):
            return {"t": "float", "v": "nan"}
        if math.isinf(value):
            return {"t": "float", "v": "inf" if value > 0 else "-inf"}
        return {"t": "float", "v": value}
    if isinstance(value, complex):
        return {"t": "complex", "v": [value.real, value.imag]}
    if isinstance(value, (decimal.Decimal, fractions.Fraction)):
        return {"t": "float", "v": float(value)}
    if isinstance(value, str):
        if len(value.encode("utf-8", "replace")) > 1024 * 1024:
            raise ValueError("too_large")
        return {"t": "str", "v": value}
    if isinstance(value, (dt.datetime, dt.date, dt.time, dt.timedelta)):
        return {"t": type(value).__name__, "v": value.isoformat()}
    if isinstance(value, range):
        return {"t": "list", "v": [_tag(item, depth + 1) for item in value]}
    if isinstance(value, (list, tuple)):
        return {"t": "tuple" if isinstance(value, tuple) else "list",
                "v": [_tag(item, depth + 1) for item in value]}
    if isinstance(value, (set, frozenset)):
        return {"t": "set", "v": [_tag(item, depth + 1) for item in value]}
    if isinstance(value, dict):
        return {"t": "dict", "v": [[_tag(k, depth + 1), _tag(v, depth + 1)] for k, v in value.items()]}
    return None


def _count(value) -> int:
    if isinstance(value, dict):
        return 1 + sum(_count(v) for v in value.values())
    if isinstance(value, (list, tuple, set)):
        return 1 + sum(_count(v) for v in value)
    return 1


def _qualified(value) -> str:
    cls = type(value)
    return f"{cls.__module__}.{cls.__qualname__}"


def export_value(value, out_dir: str, name: str) -> dict:
    """Export ``value`` and return its metadata dict (no exception on bad types)."""
    try:
        tag = _tag(value)
    except ValueError as exc:
        return {"name": name, "status": "too_large", "kind": "none", "type": _qualified(value),
                "note": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"name": name, "status": "unsupported", "kind": "none", "type": _qualified(value),
                "note": str(exc)}

    if tag is not None:
        if _count(value) > MAX_JSON_LEAVES:
            return {"name": name, "status": "too_large", "kind": "none", "type": _qualified(value)}
        try:
            filename = _save_json(out_dir, name, {"type": _qualified(value), "value": tag})
        except (TypeError, ValueError) as exc:
            return {"name": name, "status": "unsupported", "kind": "none",
                    "type": _qualified(value), "note": str(exc)}
        return {"name": name, "status": "ok", "kind": "json", "file": filename,
                "type": _qualified(value)}

    # numpy arrays
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        np = None
    if np is not None and isinstance(value, np.ndarray):
        if value.dtype == object:
            try:
                return export_value(value.tolist(), out_dir, name)
            except Exception:  # noqa: BLE001
                return {"name": name, "status": "unsupported", "kind": "none",
                        "type": _qualified(value)}
        path = os.path.join(out_dir, f"{name}.npy")
        np.save(path, value, allow_pickle=False)
        return {"name": name, "status": "ok", "kind": "npy", "file": f"{name}.npy",
                "type": _qualified(value), "dtype": str(value.dtype), "shape": list(value.shape)}
    if np is not None and isinstance(value, np.generic):
        return export_value(value.item(), out_dir, name)

    # pandas objects
    try:
        import pandas as pd
        import pyarrow as pa
        import pyarrow.ipc as ipc
    except Exception:  # noqa: BLE001
        pd = None
    if pd is not None and isinstance(value, (pd.Series, pd.DataFrame, pd.Index, pd.Categorical)):
        try:
            if isinstance(value, pd.Index):
                frame = value.to_series().to_frame(name=value.name or "index")
            elif isinstance(value, pd.Categorical):
                frame = pd.DataFrame({"value": value})
            elif isinstance(value, pd.Series):
                frame = value.to_frame(name=value.name or "value")
            else:
                frame = value
            note = None
            try:
                table = pa.Table.from_pandas(frame, preserve_index=True)
            except Exception:  # noqa: BLE001 - mixed object columns
                frame = frame.copy()
                for column in frame.columns:
                    if frame[column].dtype == object:
                        frame[column] = frame[column].astype(str)
                note = "object_cast"
                table = pa.Table.from_pandas(frame, preserve_index=True)
            path = os.path.join(out_dir, f"{name}.arrow")
            with ipc.new_file(path, table.schema) as writer:
                writer.write_table(table)
            if os.path.getsize(path) > MAX_BYTES:
                os.unlink(path)
                return {"name": name, "status": "too_large", "kind": "none",
                        "type": _qualified(value)}
            return {"name": name, "status": "ok", "kind": "arrow", "file": f"{name}.arrow",
                    "type": _qualified(value), "note": note}
        except Exception as exc:  # noqa: BLE001
            return {"name": name, "status": "unsupported", "kind": "none",
                    "type": _qualified(value), "note": str(exc)}

    return {"name": name, "status": "unsupported", "kind": "none", "type": _qualified(value)}


def figure_summary(fig) -> dict:
    """Summarise a matplotlib figure without importing pyplot."""
    axes_out = []
    try:
        axes_list = list(fig.axes)
    except Exception:  # noqa: BLE001
        axes_list = []
    for ax in axes_list:
        entry = {
            "title": ax.get_title() or None,
            "xlabel": ax.get_xlabel() or None,
            "ylabel": ax.get_ylabel() or None,
            "legend": [t.get_text() for t in (ax.get_legend().get_texts() if ax.get_legend() else [])],
            "kind": "unknown",
            "series": 0,
            "bars": None,
            "lines": [],
            "scatter": [],
            "hist": None,
            "pie": None,
            "images": 0,
            "xticklabels": [t.get_text() for t in ax.get_xticklabels()],
        }
        try:
            containers = list(ax.containers)
        except Exception:  # noqa: BLE001
            containers = []
        if containers:
            bars = []
            for container in containers:
                try:
                    heights = [float(p.get_height()) for p in container.patches]
                    labels = [p.get_label() for p in container.patches]
                except Exception:  # noqa: BLE001
                    continue
                if heights:
                    bars.append({"labels": labels, "heights": heights})
            if bars:
                entry["kind"] = "bar"
                entry["series"] = len(bars)
                entry["bars"] = bars[0]
        try:
            lines = [ln for ln in ax.get_lines()]
            if lines and entry["kind"] == "unknown":
                entry["kind"] = "line"
                entry["series"] = len(lines)
                for ln in lines:
                    xs, ys = ln.get_data()
                    entry["lines"].append({"x": [float(x) for x in xs], "y": [float(y) for y in ys]})
        except Exception:  # noqa: BLE001
            pass
        try:
            collections = list(ax.collections)
            if collections and entry["kind"] == "unknown":
                points = []
                for coll in collections:
                    offsets = coll.get_offsets()
                    points.extend([[float(x), float(y)] for x, y in offsets[:5000]])
                if points:
                    entry["kind"] = "scatter"
                    entry["series"] = len(collections)
                    entry["scatter"] = points
        except Exception:  # noqa: BLE001
            pass
        try:
            wedges = [p for p in ax.patches if p.__class__.__name__ == "Wedge"]
            if wedges and entry["kind"] == "unknown":
                entry["kind"] = "pie"
                entry["series"] = 1
                entry["pie"] = [float(w.theta2 - w.theta1) for w in wedges]
        except Exception:  # noqa: BLE001
            pass
        try:
            entry["images"] = len(ax.images)
            if ax.images and entry["kind"] == "unknown":
                entry["kind"] = "image"
        except Exception:  # noqa: BLE001
            pass
        axes_out.append(entry)
    return {"axes": axes_out, "suptitle": getattr(fig, "_suptitle", None).get_text() if getattr(fig, "_suptitle", None) else None}
