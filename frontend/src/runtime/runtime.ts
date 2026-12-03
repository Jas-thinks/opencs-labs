/**
 * Page-wide Python runtime: one Pyodide worker shared by every code cell.
 *
 * The worker is created lazily (first warm() or run()), so pages without
 * runnable cells never download Pyodide. A run that exceeds its time limit, or
 * that the learner stops, terminates the worker; the next run boots a fresh
 * one (namespaces are lost, which the UI explains).
 */
import { useSyncExternalStore } from "react";
import type { NotebookOutput } from "../api/types";
import {
  datasetRootFor,
  referencedDatasetDirs,
  referencedDatasetFiles,
  type CheckResult,
  type CheckSpec,
  type RunError,
  type WorkerRequest,
  type WorkerResponse,
} from "./protocol";

export type RuntimeStatus = "idle" | "loading" | "ready" | "busy" | "failed";
export interface RuntimeSnapshot {
  status: RuntimeStatus;
  message: string;
  python?: string;
}

export interface RunOptions {
  namespace: string;
  /** Dataset slugs ("tips" or "tips/v1") to mount besides paths found in the code. */
  datasets?: string[];
  /** Extra dataset files (slug/vN/file) discovered from the whole document. */
  files?: string[];
  /** Mount root override; inferred from the code when omitted. */
  datasetRoot?: string;
  timeoutMs?: number;
}

export interface RunResult {
  ok: boolean;
  outputs: NotebookOutput[];
  error?: RunError;
  /** Per-test results when the run was a check. */
  tests?: CheckResult[];
  durationMs: number;
  /** Set when the run was cut short (timeout or Stop) and the worker restarted. */
  interrupted?: "timeout" | "stopped";
}

export const DEFAULT_TIMEOUT_MS = 10_000;

type Pending = {
  resolve: (result: RunResult) => void;
  timeoutMs: number;
  timer?: ReturnType<typeof setTimeout>;
};

type WorkerLike = Pick<Worker, "postMessage" | "terminate"> & {
  onmessage: ((event: MessageEvent<WorkerResponse>) => void) | null;
  onerror: ((event: ErrorEvent) => void) | null;
};

export type WorkerFactory = () => WorkerLike;

const defaultFactory: WorkerFactory = () =>
  new Worker(new URL("./pyodide.worker.ts", import.meta.url), { type: "module" }) as WorkerLike;

const manifestFiles = new Map<string, Promise<string>>();

/** Resolve a dataset slug to its file path under the mount, via the served manifest. */
export function datasetFile(slug: string, fetcher: typeof fetch = fetch): Promise<string> {
  const key = slug.includes("/v") ? slug : `${slug}/v1`;
  let pending = manifestFiles.get(key);
  if (!pending) {
    pending = fetcher(`/dataset-files/${key}/manifest.json`)
      .then((response) => {
        if (!response.ok) throw new Error(`unknown dataset ${slug}`);
        return response.json() as Promise<{ file: string }>;
      })
      .then((manifest) => `${key}/${manifest.file}`);
    pending.catch(() => manifestFiles.delete(key));
    manifestFiles.set(key, pending);
  }
  return pending;
}

const allFiles = new Map<string, Promise<string[]>>();

/** Main file plus every extra file of a dataset version ("slug/vN"), from its served manifest. */
export function datasetAllFiles(key: string, fetcher: typeof fetch = fetch): Promise<string[]> {
  let pending = allFiles.get(key);
  if (!pending) {
    pending = fetcher(`/dataset-files/${key}/manifest.json`)
      .then((response) => {
        if (!response.ok) throw new Error(`unknown dataset ${key}`);
        return response.json() as Promise<{ file: string; extra_files?: string[] }>;
      })
      .then((manifest) => [manifest.file, ...(manifest.extra_files ?? [])].map((f) => `${key}/${f}`));
    pending.catch(() => allFiles.delete(key));
    allFiles.set(key, pending);
  }
  return pending;
}

export class PythonRuntime {
  private worker: WorkerLike | null = null;
  private snapshot: RuntimeSnapshot = { status: "idle", message: "" };
  private listeners = new Set<() => void>();
  private pending = new Map<number, Pending>();
  private nextId = 1;
  /** Incremented whenever a fresh worker (empty namespaces) is started. */
  generation = 0;

  constructor(private factory: WorkerFactory = defaultFactory) {}

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = () => this.snapshot;

  private set(next: Partial<RuntimeSnapshot>) {
    this.snapshot = { ...this.snapshot, ...next };
    this.listeners.forEach((listener) => listener());
  }

  /** Start downloading Pyodide in the background (call when a page has runnable cells). */
  warm() {
    this.ensureWorker();
  }

  private ensureWorker(): WorkerLike {
    if (this.worker) return this.worker;
    const worker = this.factory();
    this.generation += 1;
    worker.onmessage = (event) => this.onMessage(event.data);
    worker.onerror = (event) => {
      this.set({ status: "failed", message: event.message || "The Python runtime crashed." });
      this.failAll("RuntimeError", event.message || "The Python runtime crashed.");
      this.worker?.terminate();
      this.worker = null;
    };
    this.worker = worker;
    this.set({ status: "loading", message: "Starting Python…" });
    worker.postMessage({ type: "init" } satisfies WorkerRequest);
    return worker;
  }

  private onMessage(message: WorkerResponse) {
    switch (message.type) {
      case "progress":
        this.set({ message: message.message });
        break;
      case "ready":
        this.set({ status: this.pending.size ? "busy" : "ready", message: "", python: message.python });
        break;
      case "init-failed":
        this.set({ status: "failed", message: message.message });
        this.failAll("RuntimeError", `Python failed to start: ${message.message}`);
        this.worker?.terminate();
        this.worker = null;
        break;
      case "executing": {
        const entry = this.pending.get(message.id);
        if (entry && entry.timeoutMs > 0) {
          entry.timer = setTimeout(() => this.interrupt("timeout"), entry.timeoutMs);
        }
        break;
      }
      case "result": {
        const entry = this.pending.get(message.id);
        if (!entry) break;
        clearTimeout(entry.timer);
        this.pending.delete(message.id);
        if (!this.pending.size) this.set({ status: "ready" });
        entry.resolve({
          ok: message.ok,
          outputs: message.outputs,
          error: message.error,
          tests: message.tests,
          durationMs: message.durationMs,
        });
        break;
      }
    }
  }

  private failAll(ename: string, evalue: string, interrupted?: RunResult["interrupted"]) {
    for (const [, entry] of this.pending) {
      clearTimeout(entry.timer);
      const error = { ename, evalue, traceback: [`${ename}: ${evalue}`] };
      entry.resolve({
        ok: false,
        outputs: [{ output_type: "error", ...error }],
        error,
        durationMs: 0,
        interrupted,
      });
    }
    this.pending.clear();
  }

  /** Terminate the worker (time limit or Stop). Variables are lost. */
  interrupt(reason: "timeout" | "stopped" = "stopped") {
    if (!this.worker) return;
    const limit = [...this.pending.values()][0]?.timeoutMs ?? DEFAULT_TIMEOUT_MS;
    const evalue =
      reason === "timeout"
        ? `Execution exceeded ${Math.round(limit / 1000)} s and was stopped. Python was restarted, so re-run earlier cells.`
        : "Execution stopped. Python was restarted, so re-run earlier cells.";
    this.worker.terminate();
    this.worker = null;
    this.failAll(reason === "timeout" ? "TimeoutError" : "KeyboardInterrupt", evalue, reason);
    this.set({ status: "idle", message: "" });
  }

  /** Restart Python, discarding every namespace. */
  restart() {
    this.interrupt("stopped");
    this.ensureWorker();
  }

  reset(namespace: string) {
    this.worker?.postMessage({ type: "reset", namespace } satisfies WorkerRequest);
  }

  /** Run learner code in a fresh namespace, then the assertion tests (like the grader). */
  check(code: string, tests: CheckSpec[], options: RunOptions): Promise<RunResult> {
    return this.run(code, { ...options, namespace: `${options.namespace}::check` }, tests);
  }

  async run(code: string, options: RunOptions, tests?: CheckSpec[]): Promise<RunResult> {
    let files: string[];
    const allCode = [code, ...(tests ?? []).map((t) => t.code)].join("\n");
    try {
      const declared = await Promise.all((options.datasets ?? []).map((slug) => datasetFile(slug)));
      const indirect = (await Promise.all(referencedDatasetDirs(allCode).map((key) => datasetAllFiles(key)))).flat();
      files = [
        ...new Set([
          ...(options.files ?? []),
          ...declared,
          ...referencedDatasetFiles(allCode),
          ...indirect,
        ]),
      ];
    } catch (exc) {
      const evalue = String((exc as Error)?.message ?? exc);
      const error = { ename: "FileNotFoundError", evalue, traceback: [`FileNotFoundError: ${evalue}`] };
      return { ok: false, outputs: [{ output_type: "error", ...error }], error, durationMs: 0 };
    }
    const datasetRoot = options.datasetRoot ?? datasetRootFor(allCode);
    const worker = this.ensureWorker();
    const id = this.nextId++;
    return new Promise<RunResult>((resolve) => {
      this.pending.set(id, { resolve, timeoutMs: options.timeoutMs ?? DEFAULT_TIMEOUT_MS });
      if (this.snapshot.status === "ready") this.set({ status: "busy" });
      worker.postMessage({
        type: "run",
        id,
        code,
        namespace: options.namespace,
        files,
        datasetRoot,
        tests,
      } satisfies WorkerRequest);
    });
  }
}

let shared: PythonRuntime | null = null;

export function getRuntime(): PythonRuntime {
  if (!shared) shared = new PythonRuntime();
  return shared;
}

/** Test hook: replace the shared runtime (e.g. with a fake worker factory). */
export function setRuntime(runtime: PythonRuntime | null) {
  shared = runtime;
}

export function useRuntimeStatus(runtime: PythonRuntime = getRuntime()): RuntimeSnapshot {
  return useSyncExternalStore(runtime.subscribe, runtime.getSnapshot, runtime.getSnapshot);
}
