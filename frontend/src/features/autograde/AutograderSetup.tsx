import { useRef, useState } from "react";
import { ApiError, api } from "../../api/client";
import type { AutogradeMode, AutogradeTask, NotebookDocument } from "../../api/types";
import { Badge, ErrorBox, Loading } from "../../components/ui";
import { useAsync } from "../../app/useAsync";

const MODES: { key: AutogradeMode; label: string; hint: string }[] = [
  { key: "off", label: "Off", hint: "No automatic grading" },
  { key: "review", label: "Review", hint: "Auto result is a staff-only draft" },
  { key: "auto_release", label: "Auto-return", hint: "Returned automatically when every criterion is automatic" },
];

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function pollTask(assignmentId: string, taskId: string): Promise<AutogradeTask> {
  for (let i = 0; i < 90; i += 1) {
    const task = await api.autograderTask(assignmentId, taskId);
    if (task.status === "done" || task.status === "failed") return task;
    await sleep(2000);
  }
  throw new Error("The task did not finish in time");
}

export function AutograderSetup({ assignmentId }: { assignmentId: string }) {
  const state = useAsync(() => api.getAutograder(assignmentId), [assignmentId]);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const data = state.data;
  if (state.loading) return <Loading label="Loading auto-grading…" />;
  if (state.error) return <ErrorBox error={state.error} retry={state.reload} />;
  if (!data) return null;

  const specRow = data.draft ?? data.active;
  const spec = (specRow?.spec ?? {}) as {
    criteria?: Record<string, { manual?: boolean; checks?: Record<string, unknown>[]; hints?: Record<string, unknown>[] }>;
  };
  const mode = data.mode;

  async function run(label: string, task: () => Promise<{ task_id?: string } | unknown>) {
    setBusy(label);
    setError(null);
    setNotice(null);
    try {
      const result = (await task()) as { task_id?: string };
      if (result?.task_id) {
        const done = await pollTask(assignmentId, result.task_id);
        if (done.status === "failed") throw new Error(done.error ?? "Task failed");
      }
      setNotice(`${label} complete`);
      state.reload();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : (cause as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function uploadSolution(file: File) {
    setBusy("Upload solution");
    setError(null);
    try {
      const document = JSON.parse(await file.text()) as NotebookDocument;
      await api.uploadAutogradeSolution(assignmentId, file.name, document);
      setNotice("Solution uploaded");
      state.reload();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : (cause as Error).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="card stack" style={{ gap: 14 }}>
      <div className="spread">
        <h2 style={{ fontSize: 17, margin: 0 }}>Auto-grading</h2>
        <span className="small dim">
          {specRow ? `spec v${specRow.version} · ${specRow.status}` : "not configured"}
        </span>
      </div>

      <div className="row" style={{ gap: 14, flexWrap: "wrap" }}>
        {MODES.map((m) => (
          <label key={m.key} className="row small" style={{ gap: 6 }}>
            <input
              type="radio"
              name="autograde-mode"
              checked={mode === m.key}
              onChange={() =>
                run("Mode", () => api.setAutogradeMode(assignmentId, m.key))
              }
            />
            {m.label}
          </label>
        ))}
      </div>
      <span className="small dim">
        {MODES.find((m) => m.key === mode)?.hint}
        {mode === "auto_release" && !data.active ? " · verify a spec first" : ""}
      </span>

      {data.stale && (
        <div className="notice notice-warn">
          The spec is stale: {data.stale_reasons.join("; ")}. Re-verify it.
        </div>
      )}

      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        <input
          ref={fileRef}
          type="file"
          accept=".ipynb,application/json"
          style={{ display: "none" }}
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) void uploadSolution(file);
            e.target.value = "";
          }}
        />
        <button className="btn" type="button" onClick={() => fileRef.current?.click()} disabled={Boolean(busy)}>
          Upload solution
        </button>
        <button
          className="btn"
          type="button"
          disabled={Boolean(busy) || !data.solution}
          onClick={() => run("Generate", () => api.generateAutograder(assignmentId))}
        >
          {busy === "Generate" ? "Generating…" : "Generate checks"}
        </button>
        <button
          className="btn btn-primary"
          type="button"
          disabled={Boolean(busy) || !specRow}
          onClick={() => run("Verify", () => api.verifyAutograder(assignmentId))}
        >
          {busy === "Verify" ? "Verifying…" : "Verify"}
        </button>
        {data.draft?.rubric_proposal && (
          <button
            className="btn"
            type="button"
            disabled={Boolean(busy)}
            onClick={() => run("Apply rubric", () => api.applyAutograderRubric(assignmentId))}
          >
            Apply rubric proposal
          </button>
        )}
        {data.active && (
          <button
            className="btn"
            type="button"
            disabled={Boolean(busy)}
            onClick={() => run("Re-run", () => api.rerunAutograder(assignmentId))}
          >
            Re-run latest attempts
          </button>
        )}
      </div>

      {error && <div className="notice notice-error">{error}</div>}
      {notice && <Badge tone="green">{notice}</Badge>}

      {spec.criteria && Object.keys(spec.criteria).length > 0 ? (
        <div className="stack" style={{ gap: 10 }}>
          {Object.entries(spec.criteria).map(([key, criterion]) => (
            <div key={key} className="stack" style={{ gap: 4 }}>
              <div className="row" style={{ gap: 8 }}>
                <strong>{criterion.manual ? `${key} · manual` : key}</strong>
                <span className="small dim">
                  {(criterion.checks?.length ?? 0)} check(s)
                </span>
              </div>
              {(criterion.checks ?? []).map((check) => (
                <div key={String(check.id)} className="small" style={{ paddingLeft: 12 }}>
                  <span className="mono">{String(check.id)}</span>{" "}
                  <span className="dim">{String(check.kind)}</span> · {String(check.points ?? 0)} pt
                  {check.description ? ` · ${String(check.description)}` : ""}
                </div>
              ))}
              {(criterion.hints ?? []).map((hint) => (
                <div key={String(hint.id)} className="small dim" style={{ paddingLeft: 12 }}>
                  hint: {String(hint.id)}
                </div>
              ))}
            </div>
          ))}
        </div>
      ) : (
        <span className="small dim">Upload a solution and press Generate to propose checks.</span>
      )}

      {specRow?.verify_report && (
        <div className="stack" style={{ gap: 4 }}>
          <strong className="small">Verify report</strong>
          {specRow.verify_report.steps.map((step) => (
            <div key={step.step} className="small">
              <Badge tone={step.status === "pass" ? "green" : step.status === "warn" ? "amber" : "red"}>
                {step.status}
              </Badge>{" "}
              {step.step} {step.message ? <span className="dim">— {step.message}</span> : null}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
