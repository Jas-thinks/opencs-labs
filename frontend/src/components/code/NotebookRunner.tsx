import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { NotebookDocument, NotebookOutput } from "../../api/types";
import { datasetAllFiles, getRuntime, useRuntimeStatus } from "../../runtime/runtime";
import {
  datasetRootFor,
  referencedDatasetDirs,
  referencedDatasetFiles,
} from "../../runtime/protocol";
import { Prose } from "../Blocks";
import { OutputView, joinSource } from "../NotebookView";
import { CodeEditor } from "./CodeEditor";

/**
 * Run a whole .ipynb in the browser (teacher "Run in browser" quick check).
 *
 * Code cells run in order in one namespace; IPython magics and shell escapes
 * are neutralised exactly like the server grader does. Submitted outputs stay
 * visible next to the fresh ones for comparison. Nothing is saved.
 */
const MAGIC = /^(\s*)[%!].*$/gm;

export function neutraliseMagics(source: string): string {
  if (/^\s*%%/.test(source)) return "pass  # cell magic skipped in the browser";
  return source.replace(MAGIC, "$1pass");
}

interface CellState {
  code: string;
  outputs: NotebookOutput[] | null;
  status: "idle" | "queued" | "running" | "ok" | "error";
  durationMs?: number;
}

export function NotebookRunner({ document, namespace }: { document: NotebookDocument; namespace: string }) {
  const runtime = getRuntime();
  const status = useRuntimeStatus(runtime);
  const cells = useMemo(() => document.cells ?? [], [document]);
  const [state, setState] = useState<Record<number, CellState>>(() =>
    Object.fromEntries(
      cells.map((c, i) => [i, { code: joinSource(c.source), outputs: null, status: "idle" as const }]),
    ),
  );
  const [running, setRunning] = useState(false);
  const cancel = useRef(false);
  const codeIndexes = cells.map((c, i) => (c.cell_type === "code" ? i : -1)).filter((i) => i >= 0);

  // Datasets are a property of the notebook, not of one cell: mount every file
  // referenced anywhere before the first run, under the root the notebook was
  // authored for (the cluster uses /home/student/opencs/datasets/serving).
  const documentSource = useMemo(
    () => cells.map((cell) => joinSource(cell.source)).join("\n"),
    [cells],
  );
  const directFiles = useMemo(() => referencedDatasetFiles(documentSource), [documentSource]);
  const datasetDirs = useMemo(() => referencedDatasetDirs(documentSource), [documentSource]);
  const datasetRoot = useMemo(() => datasetRootFor(documentSource), [documentSource]);
  const [dirFiles, setDirFiles] = useState<string[]>([]);
  useEffect(() => {
    let active = true;
    if (datasetDirs.length === 0) {
      setDirFiles([]);
      return () => {
        active = false;
      };
    }
    Promise.all(datasetDirs.map((key) => datasetAllFiles(key)))
      .then((groups) => {
        if (active) setDirFiles([...new Set(groups.flat())]);
      })
      .catch(() => {
        if (active) setDirFiles([]);
      });
    return () => {
      active = false;
    };
  }, [datasetDirs]);
  const mountFiles = useMemo(
    () => [...new Set([...directFiles, ...dirFiles])],
    [directFiles, dirFiles],
  );

  const patch = (index: number, next: Partial<CellState>) =>
    setState((cur) => ({ ...cur, [index]: { ...cur[index], ...next } }));

  const runCell = useCallback(
    async (index: number, code: string) => {
      patch(index, { status: "running" });
      const result = await runtime.run(neutraliseMagics(code), {
        namespace,
        timeoutMs: 30_000,
        files: mountFiles,
        datasetRoot,
      });
      patch(index, { status: result.ok ? "ok" : "error", outputs: result.outputs, durationMs: result.durationMs });
      return result;
    },
    [datasetRoot, mountFiles, namespace, runtime],
  );

  async function runAll() {
    setRunning(true);
    cancel.current = false;
    runtime.reset(namespace);
    setState((cur) => {
      const next = { ...cur };
      for (const i of codeIndexes) next[i] = { ...next[i], status: "queued", outputs: null };
      return next;
    });
    for (const index of codeIndexes) {
      if (cancel.current) break;
      const result = await runCell(index, state[index].code);
      if (!result.ok) {
        cancel.current = true;
      }
    }
    setState((cur) => {
      const next = { ...cur };
      for (const i of codeIndexes) if (next[i].status === "queued") next[i] = { ...next[i], status: "idle" };
      return next;
    });
    setRunning(false);
  }

  const done = codeIndexes.filter((i) => state[i].status === "ok").length;
  const failed = codeIndexes.find((i) => state[i].status === "error");
  const savedExecuted = codeIndexes.filter((i) => cells[i].execution_count != null).length;
  const savedOutputs = codeIndexes.filter((i) => (cells[i].outputs ?? []).length > 0).length;
  const showSavedSummary = done === 0 && !running && failed === undefined;

  return (
    <div className="nb nb-runner">
      <div className="spread" style={{ marginBottom: 10, gap: 8, flexWrap: "wrap" }}>
        <div className="small dim">
          {status.status === "loading"
            ? status.message || "Starting Python…"
            : showSavedSummary
              ? `Showing the submitted notebook · ${savedExecuted}/${codeIndexes.length} code cells executed${savedOutputs ? ` · ${savedOutputs} with saved outputs` : ""}`
              : `${done}/${codeIndexes.length} code cells ran in this browser`}
          {failed !== undefined && <span style={{ color: "var(--red)" }}> · stopped at cell {failed + 1}</span>}
        </div>
        <div className="row" style={{ gap: 6 }}>
          {running ? (
            <button
              className="btn btn-sm btn-danger"
              type="button"
              onClick={() => {
                cancel.current = true;
                runtime.interrupt("stopped");
              }}
            >
              ■ Stop
            </button>
          ) : (
            <button className="btn btn-sm btn-primary" type="button" onClick={runAll}>
              ▶ Run all
            </button>
          )}
          <button className="btn btn-sm btn-ghost" type="button" disabled={running} onClick={() => runtime.restart()}>
            Restart Python
          </button>
        </div>
      </div>
      {cells.map((cell, index) => {
        if (cell.cell_type === "markdown") {
          return (
            <div key={index} className="nb-cell nb-markdown">
              <Prose text={joinSource(cell.source)} />
            </div>
          );
        }
        if (cell.cell_type !== "code") return null;
        const s = state[index];
        const submitted = cell.outputs ?? [];
        return (
          <div key={index} className={`nb-cell runner-cell is-${s.status}`} data-code-cell="">
            <div className="spread">
              <div className="nb-prompt">
                In [{s.status === "running" ? "*" : s.status === "ok" || s.status === "error" ? codeIndexes.indexOf(index) + 1 : cell.execution_count ?? " "}]:
                {s.durationMs !== undefined && s.status !== "running" && (
                  <span className="dim"> {(s.durationMs / 1000).toFixed(2)} s</span>
                )}
              </div>
              <button
                className="btn btn-ghost btn-sm"
                type="button"
                disabled={running}
                onClick={() => runCell(index, s.code)}
              >
                ▶ Run cell
              </button>
            </div>
            <CodeEditor
              value={s.code}
              onChange={(code) => patch(index, { code })}
              onRun={() => !running && runCell(index, s.code)}
              label={`Cell ${index + 1}`}
            />
            {submitted.length > 0 && (
              <div className="nb-outputs runner-submitted">
                <div className="runner-tag">
                  Submitted output{cell.execution_count != null ? ` · In [${cell.execution_count}]` : ""}
                </div>
                {submitted.map((output, i) => (
                  <OutputView key={i} output={output} />
                ))}
              </div>
            )}
            {s.outputs && s.outputs.length > 0 && (
              <div className="nb-outputs">
                <div className="runner-tag">Output in your browser</div>
                {s.outputs.map((output, i) => (
                  <OutputView key={i} output={output} />
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
