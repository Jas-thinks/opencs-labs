/// <reference lib="webworker" />
/**
 * Pyodide (CPython on WebAssembly) running in a dedicated module worker.
 *
 * - Loaded from the same origin (/pyodide/, self-hosted, immutable cache).
 * - Each "namespace" is an independent globals dict, so cells in one lesson
 *   build on each other like a notebook while lessons stay isolated.
 * - The page enforces time limits by terminating this worker; nothing here
 *   needs to cooperate with that.
 */
import type { NotebookOutput } from "../api/types";
import {
  DATASET_MOUNT,
  DATASET_PREFIXES,
  PYODIDE_VERSION,
  type CheckResult,
  type RunError,
  type WorkerRequest,
  type WorkerResponse,
} from "./protocol";

declare const self: DedicatedWorkerGlobalScope;

type PyProxy = { toJs: (opts?: object) => unknown; destroy: () => void };
type Pyodide = {
  version: string;
  FS: {
    mkdirTree: (path: string) => void;
    writeFile: (path: string, data: Uint8Array) => void;
    symlink?: (target: string, path: string) => void;
    analyzePath: (path: string) => { exists: boolean };
  };
  globals: { get: (name: string) => (...args: unknown[]) => PyProxy };
  runPython: (code: string) => unknown;
  toPy: (value: unknown) => unknown;
  loadPackage: (packages: string | string[], opts?: object) => Promise<unknown>;
  loadPackagesFromImports: (code: string, opts?: object) => Promise<unknown>;
};

const BOOTSTRAP = String.raw`
import ast, base64, io, linecache, os, sys, time, traceback, types, warnings

# Agg everywhere: figures are captured as PNG after each run, and the browser
# backend (backend_pyodide) needs a DOM that a worker does not have.
os.environ["MPLBACKEND"] = "Agg"
warnings.filterwarnings("ignore", message=".*non-interactive.*")

_namespaces = {}
_MPL_PATCHED = [False]

class _Collector:
    def __init__(self):
        self.outputs = []
    def stream(self, name, text):
        if not text:
            return
        last = self.outputs[-1] if self.outputs else None
        if last and last.get("output_type") == "stream" and last.get("name") == name:
            last["text"] += text
        else:
            self.outputs.append({"output_type": "stream", "name": name, "text": text})
    def display(self, obj, kind="display_data"):
        data = {}
        html = getattr(obj, "_repr_html_", None)
        if callable(html):
            try:
                rendered = html()
                if rendered:
                    data["text/html"] = rendered
            except Exception:
                pass
        try:
            data["text/plain"] = repr(obj)
        except Exception as exc:
            data["text/plain"] = "<unrepresentable: %s>" % exc
        self.outputs.append({"output_type": kind, "data": data})
    def figures(self):
        plt = sys.modules.get("matplotlib.pyplot")
        if plt is None:
            return
        for num in plt.get_fignums():
            fig = plt.figure(num)
            buf = io.BytesIO()
            fig.savefig(buf, format="png", bbox_inches="tight", dpi=96)
            self.outputs.append({"output_type": "display_data",
                                 "data": {"image/png": base64.b64encode(buf.getvalue()).decode("ascii"),
                                          "text/plain": "<Figure>"}})
        plt.close("all")

class _Writer(io.TextIOBase):
    def __init__(self, collector, name):
        self.collector, self.name = collector, name
    def writable(self):
        return True
    def write(self, text):
        self.collector.stream(self.name, text)
        return len(text)

_current = [None]

def _patch_matplotlib():
    if _MPL_PATCHED[0] or "matplotlib" not in sys.modules:
        return
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.show = lambda *a, **k: _current[0] and _current[0].figures()
    _MPL_PATCHED[0] = True

def _display(*objs, **kwargs):
    for obj in objs:
        _current[0].display(obj)

def _namespace(key):
    ns = _namespaces.get(key)
    if ns is None:
        ns = {"__name__": "__main__", "__builtins__": __builtins__, "display": _display}
        _namespaces[key] = ns
    return ns

def _reset(key):
    _namespaces.pop(key, None)

def _user_frames(tb):
    while tb is not None and not tb.tb_frame.f_code.co_filename.startswith("<cell"):
        tb = tb.tb_next
    return tb

def _short_traceback(exc):
    """Learner-friendly traceback: only frames from the learner's cell, plus the error line."""
    if isinstance(exc, SyntaxError):
        return traceback.format_exception_only(type(exc), exc)
    frames = traceback.extract_tb(_user_frames(exc.__traceback__))
    mine = [f for f in frames if f.filename.startswith("<cell")]
    hidden = len(frames) - len(mine)
    out = ["Traceback (most recent call last):\n"]
    out += traceback.format_list(mine)
    if hidden:
        out.append("  ... %d frame%s inside libraries hidden\n" % (hidden, "" if hidden == 1 else "s"))
    out += traceback.format_exception_only(type(exc), exc)
    return out

def _run(code, key):
    ns = _namespace(key)
    col = _Collector()
    _current[0] = col
    out, err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = _Writer(col, "stdout"), _Writer(col, "stderr")
    error = None
    try:
        _patch_matplotlib()
        # Let tracebacks show the learner's source line.
        linecache.cache["<cell>"] = (len(code), None, code.splitlines(True), "<cell>")
        tree = ast.parse(code, "<cell>", "exec")
        last = None
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last = ast.Expression(tree.body.pop().value)
        exec(compile(tree, "<cell>", "exec"), ns)
        _patch_matplotlib()
        if last is not None:
            value = eval(compile(last, "<cell>", "eval"), ns)
            if value is not None:
                ns["_"] = value
                col.display(value, "execute_result")
        col.figures()
    except BaseException as exc:  # noqa: BLE001 - report everything, incl. SystemExit
        try:
            col.figures()
        except Exception:
            pass
        lines = _short_traceback(exc)
        error = {"ename": type(exc).__name__, "evalue": str(exc), "traceback": ["".join(lines)]}
        col.outputs.append({"output_type": "error", **error})
    finally:
        sys.stdout, sys.stderr = out, err
        _current[0] = None
    return {"outputs": col.outputs, "error": error}

def _check(code, tests, key):
    """Run learner code in a fresh namespace, then each assertion test in it.

    Mirrors notebook-image/grade_runner.py: a test passes when exec raises
    nothing; the message is "Type: message".
    """
    _reset(key)
    run = _run(code, key)
    ns = _namespace(key)
    results = []
    for test in tests:
        if run["error"] is not None:
            results.append({"id": test["id"], "passed": False,
                            "message": "your code raised %s before the checks ran" % run["error"]["ename"]})
            continue
        out, err = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = io.StringIO()
        try:
            exec(compile(test["code"], "<check>", "exec"), ns)
            results.append({"id": test["id"], "passed": True, "message": ""})
        except BaseException as exc:  # noqa: BLE001
            text = str(exc)
            results.append({"id": test["id"], "passed": False,
                            "message": (type(exc).__name__ + (": " + text if text else ""))[:500]})
        finally:
            sys.stdout, sys.stderr = out, err
    _reset(key)
    return {"outputs": run["outputs"], "error": run["error"], "tests": results}
`;

let booting: Promise<Pyodide> | null = null;
const mounted = new Set<string>();

function post(message: WorkerResponse) {
  self.postMessage(message);
}

async function boot(): Promise<Pyodide> {
  const base = new URL("/pyodide/", self.location.origin).href;
  post({ type: "progress", message: "Downloading Python runtime…" });
  const mod = (await import(/* @vite-ignore */ `${base}pyodide.mjs`)) as {
    loadPyodide: (opts: object) => Promise<Pyodide>;
  };
  const py = await mod.loadPyodide({ indexURL: base, stdout: () => {}, stderr: () => {} });
  post({ type: "progress", message: "Loading numpy and pandas…" });
  await py.loadPackagesFromImports("import numpy, pandas", { messageCallback: () => {} });
  await py.loadPackage("tzdata", { messageCallback: () => {} });
  py.runPython(BOOTSTRAP);
  const python = String(py.runPython("import sys; sys.version.split()[0]"));
  post({ type: "ready", version: py.version || PYODIDE_VERSION, python });
  return py;
}

async function mount(py: Pyodide, files: string[], root: string = DATASET_MOUNT) {
  // Mount under the root the notebook was authored for, and expose the same
  // file at every other known root (symlink, so large datasets are not copied).
  const roots = [...new Set([root, ...DATASET_PREFIXES])];
  const primary = roots[0];
  for (const rel of files) {
    const key = `${primary}\u0000${rel}`;
    if (mounted.has(key)) continue;
    const response = await fetch(new URL(`/dataset-files/${rel}`, self.location.origin).href);
    if (!response.ok) throw new Error(`dataset file not available: ${rel} (HTTP ${response.status})`);
    const bytes = new Uint8Array(await response.arrayBuffer());
    const target = `${primary}/${rel}`;
    py.FS.mkdirTree(target.slice(0, target.lastIndexOf("/")));
    py.FS.writeFile(target, bytes);
    for (const other of roots.slice(1)) {
      const alias = `${other}/${rel}`;
      if (alias === target) continue;
      try {
        py.FS.mkdirTree(alias.slice(0, alias.lastIndexOf("/")));
        if (py.FS.symlink) py.FS.symlink(target, alias);
        else if (bytes.byteLength <= 1024 * 1024) py.FS.writeFile(alias, bytes);
      } catch {
        // A failed alias must not block the primary mount.
      }
    }
    mounted.add(key);
  }
}

async function handle(request: WorkerRequest) {
  if (request.type === "init") {
    if (!booting) booting = boot();
    try {
      await booting;
    } catch (exc) {
      booting = null;
      post({ type: "init-failed", message: String((exc as Error)?.message ?? exc) });
    }
    return;
  }
  if (!booting) booting = boot();
  const py = await booting;
  if (request.type === "reset") {
    py.globals.get("_reset")(request.namespace);
    return;
  }
  const started = performance.now();
  try {
    await mount(py, request.files, request.datasetRoot || DATASET_MOUNT);
    const imports = [request.code, ...(request.tests ?? []).map((t) => t.code)].join("\n");
    await py.loadPackagesFromImports(imports, { messageCallback: () => {} });
    post({ type: "executing", id: request.id });
    const proxy = request.tests
      ? py.globals.get("_check")(request.code, py.toPy(request.tests), request.namespace)
      : py.globals.get("_run")(request.code, request.namespace);
    const result = proxy.toJs({ dict_converter: Object.fromEntries }) as {
      outputs: NotebookOutput[];
      error: RunError | null;
      tests?: CheckResult[];
    };
    proxy.destroy();
    post({
      type: "result",
      id: request.id,
      ok: !result.error,
      outputs: result.outputs,
      error: result.error ?? undefined,
      tests: result.tests,
      durationMs: performance.now() - started,
    });
  } catch (exc) {
    const message = String((exc as Error)?.message ?? exc);
    post({
      type: "result",
      id: request.id,
      ok: false,
      outputs: [{ output_type: "error", ename: "RuntimeError", evalue: message, traceback: [message] }],
      error: { ename: "RuntimeError", evalue: message, traceback: [message] },
      durationMs: performance.now() - started,
    });
  }
}

// Serialise requests: Python is single-threaded and cells must run in order.
let queue: Promise<void> = Promise.resolve();
self.onmessage = (event: MessageEvent<WorkerRequest>) => {
  queue = queue.then(() => handle(event.data));
};
