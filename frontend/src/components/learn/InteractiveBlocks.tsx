import { useState } from "react";
import type { BookRefBlock, CheckSpec, DebugBlock, ExerciseBlock, QuizBlock } from "../../api/types";
import type { CheckResult } from "../../runtime/protocol";
import { getRuntime } from "../../runtime/runtime";
import { Prose } from "../Blocks";
import { CodeCell } from "../code/CodeCell";
import { useLesson } from "./LessonContext";

/** Results list shared by exercise, debug and practice sandboxes. */
export function CheckResults({
  results,
  specs,
}: {
  results: CheckResult[];
  specs: { id: string; description?: string }[];
}) {
  const passed = results.filter((r) => r.passed).length;
  return (
    <div className={`check-panel${passed === results.length ? " is-pass" : " is-fail"}`} role="status">
      <div className="check-summary">
        {passed === results.length ? "✓ All checks passed" : `${passed} of ${results.length} checks passed`}
      </div>
      <ul className="check-list">
        {results.map((r) => (
          <li key={r.id}>
            <span className={r.passed ? "check-pass" : "check-fail"}>{r.passed ? "✓" : "✕"}</span>
            <span>
              {specs.find((s) => s.id === r.id)?.description || r.id}
              {!r.passed && r.message && <div className="check-msg">{r.message}</div>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Hints({ hints, onReveal }: { hints: string[]; onReveal: () => void }) {
  const [shown, setShown] = useState(0);
  if (!hints.length) return null;
  return (
    <div className="hints">
      {hints.slice(0, shown).map((hint, index) => (
        <div key={index} className="hint">
          <span className="hint-label">Hint {index + 1}</span> <Prose text={hint} />
        </div>
      ))}
      {shown < hints.length && (
        <button
          className="btn btn-ghost btn-sm"
          type="button"
          onClick={() => {
            setShown((n) => n + 1);
            onReveal();
          }}
        >
          💡 {shown === 0 ? "Show a hint" : "Another hint"}
        </button>
      )}
    </div>
  );
}

/** Shared engine for exercise and debug blocks: edit, run, check, hints, solution. */
function CheckedCell({
  blockId,
  label,
  starter,
  setup,
  datasets,
  checks,
  hints,
  solution,
  revealAfter,
  solutionLabel,
  timeoutMs = 20_000,
}: {
  blockId: string;
  label: string;
  starter: string;
  setup?: string;
  datasets?: string[];
  checks: CheckSpec[];
  hints: string[];
  solution?: string;
  revealAfter: number;
  solutionLabel: string;
  timeoutMs?: number;
}) {
  const lesson = useLesson();
  const runtime = getRuntime();
  const [results, setResults] = useState<CheckResult[] | null>(null);
  const [checking, setChecking] = useState(false);
  const [failures, setFailures] = useState(0);
  const [showSolution, setShowSolution] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const already = lesson?.passed(blockId) ?? false;
  const namespace = lesson?.namespace ?? `block:${blockId}`;
  const allDatasets = [...(lesson?.datasets ?? []), ...(datasets ?? [])];

  async function check(code: string) {
    setChecking(true);
    setErrorText(null);
    try {
      const source = setup ? `${setup}\n\n${code}` : code;
      const result = await runtime.check(source, checks, { namespace, datasets: allDatasets, timeoutMs });
      const tests = result.tests ?? [];
      setResults(tests);
      if (result.error && !tests.length) setErrorText(`${result.error.ename}: ${result.error.evalue}`);
      const ok = tests.length > 0 && tests.every((t) => t.passed);
      if (!ok) setFailures((n) => n + 1);
      lesson?.track(ok ? "check_pass" : "check_fail", blockId);
      lesson?.onCheck(blockId, ok);
    } finally {
      setChecking(false);
    }
  }

  const canReveal = solution && (failures >= revealAfter || already || results?.every((r) => r.passed));

  return (
    <CodeCell
      cellId={`${lesson?.lessonSlug ?? "page"}:${blockId}`}
      source={starter}
      namespace={namespace}
      datasets={allDatasets}
      setup={setup}
      label={label}
      timeoutMs={timeoutMs}
      onRun={() => lesson?.track("run", blockId)}
      actions={(code) => (
        <button className="btn btn-sm" type="button" disabled={checking} onClick={() => check(code)}>
          {checking ? "Checking…" : "✓ Check"}
        </button>
      )}
      footer={
        <div className="stack-sm" style={{ marginTop: 8 }}>
          {errorText && <div className="notice notice-error">{errorText}</div>}
          {results && <CheckResults results={results} specs={checks} />}
          {already && !results && <div className="small" style={{ color: "var(--green)" }}>✓ You solved this before.</div>}
          <Hints hints={hints} onReveal={() => lesson?.track("hint", blockId)} />
          {canReveal && (
            <details open={showSolution} onToggle={(e) => setShowSolution((e.target as HTMLDetailsElement).open)}>
              <summary className="small" style={{ cursor: "pointer" }}>
                {solutionLabel}
              </summary>
              <pre className="code-block">
                <code>{solution}</code>
              </pre>
            </details>
          )}
        </div>
      }
    />
  );
}

export function ExerciseBlockView({ block }: { block: ExerciseBlock }) {
  return (
    <section className="learn-exercise">
      <div className="learn-block-head">
        <span className="learn-chip">Exercise</span>
        {block.title && <strong>{block.title}</strong>}
      </div>
      <Prose text={block.prompt} />
      <CheckedCell
        blockId={block.id}
        label="Your code"
        starter={block.starter}
        setup={block.setup}
        datasets={block.datasets}
        checks={block.checks}
        hints={block.hints ?? []}
        solution={block.solution}
        revealAfter={block.reveal_after ?? 2}
        solutionLabel="Show a solution"
        timeoutMs={block.timeout_seconds ? Math.min(block.timeout_seconds, 120) * 1000 : undefined}
      />
    </section>
  );
}

export function DebugBlockView({ block }: { block: DebugBlock }) {
  return (
    <section className="learn-debug">
      <div className="learn-block-head">
        <span className="learn-chip learn-chip-red">Debug</span>
        {block.title && <strong>{block.title}</strong>}
        {block.error && <code className="inline-code" style={{ color: "var(--red)" }}>{block.error}</code>}
      </div>
      <Prose text={block.prompt} />
      <div className="small dim">Run it to see the real error, fix the code, then press Check.</div>
      <CheckedCell
        blockId={block.id}
        label="Broken code — fix me"
        starter={block.code}
        setup={block.setup}
        datasets={block.datasets}
        checks={block.checks}
        hints={block.hints ?? []}
        solution={block.fix ? `${block.fix}${block.explanation ? `\n\n# Why: ${block.explanation}` : ""}` : undefined}
        revealAfter={2}
        solutionLabel="Show the fix"
      />
    </section>
  );
}

export function QuizBlockView({ block }: { block: QuizBlock }) {
  const lesson = useLesson();
  const [choice, setChoice] = useState<number | null>(null);
  const [submitted, setSubmitted] = useState(false);
  const correct = choice !== null && Boolean(block.options[choice]?.correct);
  return (
    <section className="learn-quiz">
      <div className="learn-block-head">
        <span className="learn-chip learn-chip-blue">Quick check</span>
      </div>
      <Prose text={block.question} />
      <div className="quiz-options" role="radiogroup">
        {block.options.map((option, index) => {
          const state = submitted && index === choice ? (option.correct ? " is-correct" : " is-wrong") : "";
          return (
            <label key={index} className={`quiz-option${choice === index ? " is-chosen" : ""}${state}`}>
              <input
                type="radio"
                name={`quiz-${block.id}`}
                checked={choice === index}
                onChange={() => {
                  setChoice(index);
                  setSubmitted(false);
                }}
              />
              <Prose text={option.text} />
            </label>
          );
        })}
      </div>
      <div className="row" style={{ gap: 8 }}>
        <button
          className="btn btn-sm"
          type="button"
          disabled={choice === null}
          onClick={() => {
            setSubmitted(true);
            lesson?.track(correct ? "quiz_pass" : "quiz_fail", block.id);
          }}
        >
          Check answer
        </button>
        {submitted && (
          <span className="small" style={{ color: correct ? "var(--green)" : "var(--red)" }}>
            {correct ? "✓ Correct" : "✕ Not quite — try another option"}
          </span>
        )}
      </div>
      {submitted && choice !== null && block.options[choice].explain && (
        <div className="small muted">
          <Prose text={block.options[choice].explain ?? ""} />
        </div>
      )}
    </section>
  );
}

export function BookRefView({ block }: { block: BookRefBlock }) {
  const where = [
    `Chapter ${block.chapter}`,
    block.section ? `§${block.section}` : null,
    block.page ? `p. ${block.page}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <aside className="book-ref">
      <span className="book-ref-icon" aria-hidden>
        📖
      </span>
      <div>
        <div className="small dim">Read more in <em>Python for Data Analysis</em> (McKinney, 2nd ed.)</div>
        <div>
          <strong>{block.title}</strong> <span className="small dim">{where}</span>
        </div>
        {block.note && <div className="small muted">{block.note}</div>}
        {block.url && (
          <a className="small" href={block.url} target="_blank" rel="noreferrer noopener">
            Read the free online edition ↗
          </a>
        )}
      </div>
    </aside>
  );
}
