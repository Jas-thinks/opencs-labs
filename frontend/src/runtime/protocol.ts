/**
 * Message protocol between the page and the Pyodide worker.
 *
 * Outputs use the nbformat output shape so the existing safe renderers
 * (components/NotebookView.OutputView) display them unchanged.
 */
import type { NotebookOutput } from "../api/types";

export const PYODIDE_VERSION = "314.0.8";
/** Path prefix used by authored content and by notebook containers. */
export const DATASET_MOUNT = "/opt/opencs/datasets";

export type WorkerRequest =
  | { type: "init" }
  | {
      type: "run";
      id: number;
      code: string;
      namespace: string;
      /** Dataset files to mount first, as paths relative to DATASET_MOUNT. */
      files: string[];
      /** When present, run as a check: fresh namespace, then each assertion test. */
      tests?: CheckSpec[];
    }
  | { type: "reset"; namespace: string };

export type CheckSpec = { id: string; description?: string; code: string };
export type CheckResult = { id: string; passed: boolean; message: string };

export type RunError = { ename: string; evalue: string; traceback: string[] };

export type WorkerResponse =
  | { type: "progress"; message: string }
  | { type: "ready"; version: string; python: string }
  | { type: "init-failed"; message: string }
  /** Datasets and packages are in place; user code starts now (time limit starts). */
  | { type: "executing"; id: number }
  | {
      type: "result";
      id: number;
      ok: boolean;
      outputs: NotebookOutput[];
      error?: RunError;
      tests?: CheckResult[];
      durationMs: number;
    };

const MOUNT_RE = /\/opt\/opencs\/datasets\/([A-Za-z0-9._-]+\/v\d+\/[A-Za-z0-9._\/-]+)/g;

/**
 * Dataset files referenced by literal paths in the source. Content is authored
 * against the notebook container mount, so the same code runs unchanged in the
 * browser once these files are fetched into the virtual filesystem.
 */
export function referencedDatasetFiles(code: string): string[] {
  const found = new Set<string>();
  for (const match of code.matchAll(MOUNT_RE)) {
    const path = match[1].replace(/[.,)]+$/, "");
    if (!path.includes("..")) found.add(path);
  }
  return [...found];
}
