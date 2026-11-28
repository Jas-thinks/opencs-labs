import { useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../../api/client";
import type { ExerciseDetail, SandboxResult } from "../../api/types";
import { useAsync } from "../../app/useAsync";
import { CodeCell } from "../../components/code/CodeCell";
import { CheckResults } from "../../components/learn/InteractiveBlocks";
import { formatDateTime } from "../../components/kit";
import { Badge } from "../../components/ui";
import type { CheckResult } from "../../runtime/protocol";
import { getRuntime } from "../../runtime/runtime";

/**
 * LeetCode-style editor for a practice exercise.
 *
 * - Run: executes your code in the browser (Pyodide), outputs below.
 * - Run tests: the exercise's *sample* tests, in the browser, instant.
 * - Submit: authoritative grading on the server with every test, including
 *   hidden ones; recorded as a practice attempt with your source.
 */
export function PracticeSandbox({
  exercise,
  compact = false,
  onSubmitted,
}: {
  exercise: ExerciseDetail;
  compact?: boolean;
  onSubmitted?: (result: SandboxResult) => void;
}) {
  const runtime = getRuntime();
  const [sample, setSample] = useState<CheckResult[] | null>(null);
  const [sampleError, setSampleError] = useState<string | null>(null);
  const [testing, setTesting] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitResult, setSubmitResult] = useState<SandboxResult | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const history = useAsync(
    () => (compact ? Promise.resolve([] as SandboxResult[]) : api.sandboxHistory(exercise.slug)),
    [exercise.slug, compact],
  );
  const namespace = `practice:${exercise.slug}`;
  const timeoutMs = Math.min(60, Math.max(10, exercise.timeout_seconds || 30)) * 1000;

  async function runTests(code: string) {
    setTesting(true);
    setSampleError(null);
    try {
      const result = await runtime.check(code, exercise.sample_tests, {
        namespace,
        datasets: exercise.dataset_slugs,
        timeoutMs,
      });
      setSample(result.tests ?? []);
      if (result.error) setSampleError(`${result.error.ename}: ${result.error.evalue}`);
    } finally {
      setTesting(false);
    }
  }

  async function submit(code: string) {
    setSubmitting(true);
    setSubmitError(null);
    try {
      const result = await api.submitSandbox(exercise.slug, code);
      setSubmitResult(result);
      history.reload();
      onSubmitted?.(result);
    } catch (cause) {
      setSubmitError(
        cause instanceof ApiError && cause.status === 429
          ? "Too many submissions in a minute. Wait a moment and try again."
          : cause instanceof ApiError
            ? cause.message
            : "Could not submit right now.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="practice-sandbox">
      <CodeCell
        cellId={`practice:${exercise.slug}`}
        source={exercise.starter_code || "# Write your solution here\n"}
        namespace={namespace}
        datasets={exercise.dataset_slugs}
        timeoutMs={timeoutMs}
        label="Solution"
        actions={(code) => (
          <>
            {exercise.sample_tests.length > 0 && (
              <button className="btn btn-sm" type="button" disabled={testing} onClick={() => runTests(code)}>
                {testing ? "Testing…" : `Run tests (${exercise.sample_tests.length})`}
              </button>
            )}
            {exercise.has_automated_checks && (
              <button
                className="btn btn-sm btn-primary"
                type="button"
                disabled={submitting}
                onClick={() => submit(code)}
                title="Graded on the server with all tests, including hidden ones"
              >
                {submitting ? "Submitting…" : "Submit"}
              </button>
            )}
          </>
        )}
        footer={
          <div className="stack-sm" style={{ marginTop: 8 }}>
            {sampleError && <div className="notice notice-error">{sampleError}</div>}
            {sample && (
              <>
                <div className="small dim">Sample tests (in your browser)</div>
                <CheckResults results={sample} specs={exercise.sample_tests} />
              </>
            )}
            {submitError && <div className="notice notice-error">{submitError}</div>}
            {submitResult && <SubmissionVerdict result={submitResult} />}
            {exercise.hidden_test_count > 0 && !submitResult && (
              <div className="small dim">
                Submit runs {exercise.sample_tests.length + exercise.hidden_test_count} tests on the server,
                including {exercise.hidden_test_count} hidden.
              </div>
            )}
          </div>
        }
      />
      {compact ? (
        <Link className="small" to={`/practice/${exercise.slug}`}>
          Open the full exercise →
        </Link>
      ) : (
        (history.data?.length ?? 0) > 0 && (
          <section className="card stack-sm">
            <h2 style={{ margin: 0, fontSize: 15 }}>Your submissions</h2>
            <table className="data">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Result</th>
                  <th>Tests</th>
                  <th>When</th>
                  <th>Mode</th>
                </tr>
              </thead>
              <tbody>
                {history.data!.map((row) => (
                  <tr key={row.id}>
                    <td>{row.attempt_number}</td>
                    <td>
                      <Badge tone={row.passed ? "green" : "red"}>{row.passed ? "Accepted" : "Wrong answer"}</Badge>
                    </td>
                    <td>
                      {row.tests.filter((t) => t.passed).length}/{row.tests.length}
                    </td>
                    <td className="small">{formatDateTime(row.submitted_at)}</td>
                    <td className="small dim">{row.mode}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        )
      )}
    </div>
  );
}

function SubmissionVerdict({ result }: { result: SandboxResult }) {
  const passed = result.tests.filter((t) => t.passed).length;
  return (
    <div className={`verdict ${result.passed ? "is-pass" : "is-fail"}`} role="status">
      <div className="verdict-head">
        {result.passed ? "✓ Accepted" : "✕ Not accepted yet"}
        <span className="small">
          {passed}/{result.tests.length} tests · attempt {result.attempt_number}
        </span>
      </div>
      {result.message && <div className="small check-msg">{result.message}</div>}
      <ul className="check-list">
        {result.tests.map((test) => (
          <li key={test.id}>
            <span className={test.passed ? "check-pass" : "check-fail"}>{test.passed ? "✓" : "✕"}</span>
            <span>
              {test.description || test.id}{" "}
              {!test.sample && <span className="tag tag-neutral">hidden</span>}
              {!test.passed && test.message && <div className="check-msg">{test.message}</div>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
