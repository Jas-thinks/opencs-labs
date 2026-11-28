import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { NotebookOutput } from "../../api/types";
import { useOptionalAuth } from "../../app/AuthContext";
import { OutputView } from "../NotebookView";
import { getRuntime, useRuntimeStatus, type RunResult } from "../../runtime/runtime";
import { CodeEditor } from "./CodeEditor";

/**
 * Editable, runnable Python cell (Pyodide in a worker).
 *
 * - Edits are kept per user per cell in localStorage; Reset restores the original.
 * - Cells sharing a `namespace` share variables, like notebook cells.
 * - `setup` is hidden code run once per namespace before the first run.
 */
export interface CodeCellProps {
  /** Stable identifier, used for the saved draft. */
  cellId: string;
  source: string;
  namespace: string;
  datasets?: string[];
  setup?: string;
  /** Authored output, shown as "Expected output" until the learner runs the cell. */
  expected?: string;
  timeoutMs?: number;
  readOnly?: boolean;
  label?: string;
  /** Called after every run (learning events, progress). */
  onRun?: (result: RunResult, code: string) => void;
  /** Extra controls rendered in the toolbar (e.g. "Check"). Receives the current code. */
  actions?: (code: string) => ReactNode;
  /** Extra content under the outputs (e.g. check results). */
  footer?: ReactNode;
  /** Offered when the run fails with NameError (e.g. "run earlier cells"). */
  recover?: { label: string; action: () => Promise<boolean> };
  /** Controlled code (when the parent owns the draft). */
  code?: string;
  onCodeChange?: (code: string) => void;
}

const setupDone = new Map<string, number>();

export function draftKey(userId: string | number | undefined, cellId: string) {
  return `opencs:draft:${userId ?? "anon"}:${cellId}`;
}

function readDraft(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeDraft(key: string, value: string | null) {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch {
    /* storage unavailable (private mode): drafts are a convenience only */
  }
}

function focusNextCell(from: HTMLElement | null) {
  const cells = Array.from(document.querySelectorAll<HTMLElement>("[data-code-cell]"));
  const index = from ? cells.indexOf(from) : -1;
  const next = cells[index + 1];
  if (!next) return;
  next.scrollIntoView({ behavior: "smooth", block: "center" });
  const target = next.querySelector<HTMLElement>(".cm-content, textarea");
  target?.focus();
}

export function CodeCell(props: CodeCellProps) {
  const { cellId, source, namespace } = props;
  const auth = useOptionalAuth();
  const key = draftKey(auth?.user?.id, cellId);
  const runtime = getRuntime();
  const status = useRuntimeStatus(runtime);
  const [ownCode, setOwnCode] = useState(() => readDraft(key) ?? source);
  const code = props.code ?? ownCode;
  const [outputs, setOutputs] = useState<NotebookOutput[] | null>(null);
  const [result, setResult] = useState<RunResult | null>(null);
  const [running, setRunning] = useState(false);
  const [copied, setCopied] = useState(false);
  const [recovering, setRecovering] = useState(false);
  const root = useRef<HTMLDivElement | null>(null);
  const modified = code !== source;

  useEffect(() => {
    if (props.code === undefined) setOwnCode(readDraft(key) ?? source);
  }, [key, source, props.code]);

  const setCode = useCallback(
    (value: string) => {
      if (props.onCodeChange) props.onCodeChange(value);
      else setOwnCode(value);
      writeDraft(key, value === source ? null : value);
    },
    [key, props, source],
  );

  const run = useCallback(async () => {
    if (running) return;
    setRunning(true);
    try {
      const options = { namespace, datasets: props.datasets, timeoutMs: props.timeoutMs };
      if (props.setup && setupDone.get(`${namespace}\u0000${props.setup}`) !== runtime.generation) {
        const prepared = await runtime.run(props.setup, options);
        if (!prepared.ok) {
          setOutputs(prepared.outputs);
          setResult(prepared);
          return;
        }
        setupDone.set(`${namespace}\u0000${props.setup}`, runtime.generation);
      }
      const next = await runtime.run(code, options);
      setOutputs(next.outputs);
      setResult(next);
      props.onRun?.(next, code);
    } finally {
      setRunning(false);
    }
  }, [code, namespace, props, running, runtime]);

  const copy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      /* clipboard blocked */
    }
  }, [code]);

  const statusLine = useMemo(() => {
    if (running && (status.status === "loading" || status.status === "idle")) {
      return status.message || "Starting Python…";
    }
    if (running) return "Running…";
    if (!result) return null;
    if (result.interrupted === "timeout") return "Stopped: time limit reached";
    if (result.interrupted === "stopped") return "Stopped";
    const seconds = (result.durationMs / 1000).toFixed(2);
    return result.ok ? `Ran in ${seconds} s` : `${result.error?.ename ?? "Error"} after ${seconds} s`;
  }, [result, running, status]);

  return (
    <div
      className={`code-cell${result && !result.ok ? " has-error" : ""}`}
      data-code-cell=""
      ref={root}
    >
      <div className="code-cell-toolbar">
        <span className="code-cell-label">{props.label ?? "Python"}</span>
        <span className="code-cell-spacer" />
        {running ? (
          <button className="btn btn-sm btn-danger" type="button" onClick={() => runtime.interrupt("stopped")}>
            ■ Stop
          </button>
        ) : (
          <button
            className="btn btn-sm btn-primary code-cell-run"
            type="button"
            onClick={run}
            title="Run (Ctrl/Cmd+Enter)"
          >
            ▶ Run
          </button>
        )}
        {props.actions?.(code)}
        {!props.readOnly && modified && (
          <button className="btn btn-sm btn-ghost" type="button" onClick={() => setCode(source)} title="Discard your edits">
            Reset
          </button>
        )}
        <button className="btn btn-sm btn-ghost" type="button" onClick={copy}>
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <CodeEditor
        value={code}
        onChange={setCode}
        readOnly={props.readOnly}
        label={props.label ?? "Python code"}
        onRun={run}
        onRunAdvance={() => {
          void run();
          focusNextCell(root.current);
        }}
      />
      {statusLine && (
        <div className={`code-cell-status${result && !result.ok && !running ? " is-error" : ""}`} role="status">
          {statusLine}
          {modified && !running && <span className="dim"> · edited</span>}
        </div>
      )}
      {props.recover && result?.error?.ename === "NameError" && !running && (
        <div className="code-cell-recover">
          <span className="small">This cell uses a name defined in an earlier cell.</span>
          <button
            className="btn btn-sm"
            type="button"
            disabled={recovering}
            onClick={async () => {
              setRecovering(true);
              try {
                if (await props.recover!.action()) await run();
              } finally {
                setRecovering(false);
              }
            }}
          >
            {recovering ? "Running earlier cells…" : props.recover.label}
          </button>
        </div>
      )}
      {outputs && outputs.length > 0 && (
        <div className="nb-outputs code-cell-outputs">
          {outputs.map((output, index) => (
            <OutputView key={index} output={output} />
          ))}
        </div>
      )}
      {!outputs && props.expected && (
        <details className="code-cell-expected">
          <summary>Expected output</summary>
          <pre className="nb-stream">{props.expected}</pre>
        </details>
      )}
      {props.footer}
    </div>
  );
}

/** Small banner showing the shared runtime state; place once per page. */
export function RuntimeBanner() {
  const runtime = getRuntime();
  const status = useRuntimeStatus(runtime);
  if (status.status === "idle") return null;
  const text =
    status.status === "loading"
      ? status.message || "Starting Python…"
      : status.status === "failed"
        ? `Python could not start: ${status.message}`
        : `Python ${status.python ?? ""} ready in your browser`;
  return (
    <div className={`runtime-banner is-${status.status}`} role="status">
      <span className="runtime-dot" />
      <span>{text}</span>
      {(status.status === "ready" || status.status === "busy") && (
        <button className="btn btn-ghost btn-sm" type="button" onClick={() => runtime.restart()}>
          Restart Python
        </button>
      )}
      {status.status === "failed" && (
        <button className="btn btn-ghost btn-sm" type="button" onClick={() => runtime.restart()}>
          Retry
        </button>
      )}
    </div>
  );
}
