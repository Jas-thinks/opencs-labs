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
/**
 * The 12-node deployment mounts the serving tree at this path and the dataset
 * snippet inserts absolute paths under it. The browser runtime mounts the same
 * files here (and at DATASET_MOUNT) so submitted notebooks run unchanged.
 */
export const DATASET_SERVING_MOUNT = "/home/student/opencs/datasets/serving";

export const DATASET_PREFIXES = [DATASET_MOUNT, DATASET_SERVING_MOUNT];

export type WorkerRequest =
  | { type: "init" }
  | {
      type: "run";
      id: number;
      code: string;
      namespace: string;
      /** Dataset files to mount first, as paths relative to the mount root. */
      files: string[];
      /**
       * Absolute directory the files are mounted under. Defaults to
       * DATASET_MOUNT; the grading view uses DATASET_SERVING_MOUNT when the
       * notebook contains host-style dataset paths.
       */
      datasetRoot?: string;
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

const PATH_RE =
  /(?:\/opt\/opencs\/datasets|\/home\/student\/opencs\/datasets\/serving)\/([A-Za-z0-9._-]+\/v\d+)\/([^"'\s)]*)/g;

/** Mount root a notebook's dataset paths are written for. */
export function datasetRootFor(code: string): string {
  return code.includes(`${DATASET_SERVING_MOUNT}/`) ? DATASET_SERVING_MOUNT : DATASET_MOUNT;
}

/**
 * Dataset files referenced by literal paths in the source. Content is authored
 * against the notebook container mount (either /opt/opencs/datasets or the
 * cluster's serving path), so the same code runs unchanged in the browser once
 * these files are fetched into the virtual filesystem.
 */
export function referencedDatasetFiles(code: string): string[] {
  const found = new Set<string>();
  for (const match of code.matchAll(PATH_RE)) {
    const rest = match[2].replace(/[.,]+$/, "");
    if (!rest || rest.endsWith("/") || rest.includes("{") || match[0].includes("..")) continue;
    found.add(`${match[1]}/${rest}`);
  }
  return [...found];
}

/**
 * Datasets whose files are addressed indirectly — a directory prefix
 * (`base = ".../movielens-1m/v1/"`) or a template (`f".../yob{year}.txt"`).
 * Every file listed in their manifest is mounted.
 */
export function referencedDatasetDirs(code: string): string[] {
  const found = new Set<string>();
  for (const match of code.matchAll(PATH_RE)) {
    const rest = match[2];
    if (!match[0].includes("..") && (!rest || rest.endsWith("/") || rest.includes("{"))) found.add(match[1]);
  }
  return [...found];
}
