import { useState } from "react";
import { ApiError, api } from "../../api/client";
import type { AutogradeRunOut } from "../../api/types";
import { Badge, ErrorBox, Loading } from "../../components/ui";
import { useAsync } from "../../app/useAsync";
import { AutogradeStatusChip } from "./AutogradeStatusChip";

const OUTCOME_TONE: Record<string, "green" | "red" | "amber"> = {
  passed: "green",
  failed: "red",
  missing: "red",
  error: "red",
  timeout: "red",
  not_run: "amber",
  unsupported: "amber",
};

export function AutogradePanel({
  submissionId,
  onAccept,
}: {
  submissionId: string;
  onAccept?: (run: AutogradeRunOut) => void;
}) {
  const state = useAsync(() => api.submissionAutograde(submissionId), [submissionId]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (state.loading) return <Loading label="Loading auto-grade…" />;
  if (state.error) return <ErrorBox error={state.error} retry={state.reload} />;
  const latest = state.data?.latest ?? null;

  async function gradeNow() {
    setBusy(true);
    setError(null);
    try {
      await api.autogradeSubmission(submissionId);
      state.reload();
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : (cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card stack" style={{ gap: 12 }}>
      <div className="spread">
        <h3 style={{ fontSize: 15, margin: 0 }}>Autograder</h3>
        <div className="row" style={{ gap: 8 }}>
          {latest && (
            <AutogradeStatusChip status={latest.status} score={latest.score} maxScore={latest.max_score} />
          )}
          <button className="btn small" type="button" onClick={gradeNow} disabled={busy}>
            {latest ? "Re-run" : "Auto-grade now"}
          </button>
        </div>
      </div>

      {error && <div className="notice notice-error">{error}</div>}

      {!latest && <span className="small dim">No automatic grading run yet.</span>}

      {latest && latest.status === "error" && (
        <div className="notice notice-error">The grader failed: {latest.error}</div>
      )}

      {latest && latest.score != null && (
        <div className="row" style={{ gap: 12, alignItems: "baseline" }}>
          <strong style={{ fontSize: 18 }}>
            {latest.score} / {latest.max_score ?? "?"}
          </strong>
          <span className="small dim">
            {latest.duration_s != null ? `${latest.duration_s.toFixed(1)}s` : ""}
            {latest.notebook_status && latest.notebook_status !== "ok"
              ? ` · notebook: ${latest.notebook_status}`
              : ""}
          </span>
        </div>
      )}

      {latest?.criteria?.length ? (
        <div className="stack" style={{ gap: 8 }}>
          {latest.criteria.map((criterion) => {
            const checks = latest.checks.filter((c) => c.criterion_key === criterion.key);
            return (
              <div key={criterion.criterion_id} className="stack" style={{ gap: 2 }}>
                <div className="spread">
                  <span className="small">
                    <strong>{criterion.label}</strong>
                    {criterion.manual ? <span className="dim"> · manual</span> : null}
                  </span>
                  <span className="small dim">
                    {criterion.points ?? "—"} / {criterion.max_points}
                  </span>
                </div>
                {checks.map((check) => (
                  <div key={check.id} className="small row" style={{ gap: 6, alignItems: "flex-start" }}>
                    <Badge tone={OUTCOME_TONE[check.outcome] ?? "amber"}>{check.outcome}</Badge>
                    <span className="mono">{check.id}</span>
                    {check.message ? <span className="dim">— {check.message}</span> : null}
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      ) : null}

      {latest?.notes?.length ? (
        <div className="small dim">
          Notes: {latest.notes.map((note) => note.code).join(", ")}
        </div>
      ) : null}

      {latest && latest.status === "done" && onAccept && (
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn" type="button" onClick={() => onAccept(latest)}>
            Accept into rubric
          </button>
        </div>
      )}
    </section>
  );
}
