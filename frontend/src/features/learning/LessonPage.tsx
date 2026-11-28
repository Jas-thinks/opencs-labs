import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError } from "../../api/client";
import type { Block, ContentStage, LearningEventKind } from "../../api/types";
import { useOptionalAuth } from "../../app/AuthContext";
import { useAsync } from "../../app/useAsync";
import { StageView } from "../../components/Blocks";
import { RuntimeBanner } from "../../components/code/CodeCell";
import { LessonContext, type LessonContextValue } from "../../components/learn/LessonContext";
import { Badge, ErrorBox, Loading, Progress, difficultyTone } from "../../components/ui";
import { getRuntime } from "../../runtime/runtime";
import { PracticeSandbox } from "../practice/PracticeSandbox";
import { flushEvents, trackLearning } from "./events";

const CHECKED_TYPES = new Set(["exercise", "debug"]);

function checkedBlockIds(stages: ContentStage[]): string[] {
  return stages.flatMap((stage) =>
    stage.blocks
      .filter((b): b is Extract<Block, { type: "exercise" | "debug" }> => CHECKED_TYPES.has(b.type))
      .map((b) => b.id),
  );
}

function hasRunnableCode(stages: ContentStage[]): boolean {
  return stages.some((stage) =>
    stage.blocks.some((b) => (b.type === "code" && b.runnable !== false) || CHECKED_TYPES.has(b.type)),
  );
}

function readPassed(key: string): Set<string> {
  try {
    return new Set(JSON.parse(window.localStorage.getItem(key) ?? "[]") as string[]);
  } catch {
    return new Set();
  }
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return Boolean(target.closest("input, textarea, select, [contenteditable='true'], .cm-editor"));
}

export function LessonPage() {
  const { lessonSlug = "" } = useParams();
  const navigate = useNavigate();
  const { data, loading, error, reload } = useAsync(() => api.lesson(lessonSlug), [lessonSlug]);

  const [stageIndex, setStageIndex] = useState(0);
  const [launching, setLaunching] = useState(false);
  const [launchError, setLaunchError] = useState<string | null>(null);
  const [status, setStatus] = useState<string>("not_started");

  const stages = useMemo(() => data?.content.stages ?? [], [data]);
  const auth = useOptionalAuth();
  const passedKey = `opencs:passed:${auth?.user?.id ?? "anon"}:${lessonSlug}`;
  const [passed, setPassed] = useState<Set<string>>(() => readPassed(passedKey));
  const slideRef = useRef<HTMLDivElement | null>(null);
  const touchStart = useRef<{ x: number; y: number } | null>(null);
  const stageKey = stages[stageIndex]?.key ?? "";

  useEffect(() => setPassed(readPassed(passedKey)), [passedKey]);

  useEffect(() => {
    if (hasRunnableCode(stages)) getRuntime().warm();
  }, [stages]);

  useEffect(() => {
    if (stageKey) trackLearning(lessonSlug, "view", stageKey);
  }, [lessonSlug, stageKey]);

  useEffect(() => () => void flushEvents(), [lessonSlug]);

  const goTo = useCallback(
    (index: number) => {
      const next = Math.max(0, Math.min(stages.length - 1, index));
      setStageIndex(next);
      slideRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    },
    [stages.length],
  );

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.altKey || event.ctrlKey || event.metaKey || isTypingTarget(event.target)) return;
      if (event.key === "ArrowRight") goTo(stageIndex + 1);
      else if (event.key === "ArrowLeft") goTo(stageIndex - 1);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [goTo, stageIndex]);

  // Every runnable code cell in lesson order, keyed like StageView keys them.
  const lessonCells = useMemo(
    () =>
      stages.flatMap((stage) =>
        stage.blocks.flatMap((block, index) =>
          block.type === "code" && block.runnable !== false && (!block.language || block.language === "python")
            ? [{ id: block.id ?? `${stage.key}-${index}`, source: block.source, setup: block.setup, datasets: block.datasets }]
            : [],
        ),
      ),
    [stages],
  );

  const runEarlier = useCallback(
    async (blockId: string) => {
      const index = lessonCells.findIndex((cell) => cell.id === blockId);
      const runtime = getRuntime();
      const datasets = (data?.datasets ?? []).map((d) => d.slug);
      const namespace = `lesson:${lessonSlug}`;
      for (const cell of lessonCells.slice(0, Math.max(0, index))) {
        if (cell.setup) await runtime.run(cell.setup, { namespace, datasets, timeoutMs: 60_000 });
        let code = cell.source;
        try {
          code = window.localStorage.getItem(`opencs:draft:${auth?.user?.id ?? "anon"}:${lessonSlug}:${cell.id}`) ?? code;
        } catch {
          /* storage unavailable */
        }
        const result = await runtime.run(code, { namespace, datasets: [...datasets, ...(cell.datasets ?? [])], timeoutMs: 120_000 });
        if (result.interrupted) return false;
      }
      return true;
    },
    [auth?.user?.id, data, lessonCells, lessonSlug],
  );

  const lessonContext = useMemo<LessonContextValue>(
    () => ({
      lessonSlug,
      namespace: `lesson:${lessonSlug}`,
      datasets: (data?.datasets ?? []).map((d) => d.slug),
      stage: stageKey,
      track: (kind: LearningEventKind, blockId = "") => trackLearning(lessonSlug, kind, stageKey, blockId),
      onCheck: (blockId: string, ok: boolean) => {
        if (!ok) return;
        setPassed((current) => {
          if (current.has(blockId)) return current;
          const next = new Set(current).add(blockId);
          try {
            window.localStorage.setItem(passedKey, JSON.stringify([...next]));
          } catch {
            /* storage unavailable */
          }
          return next;
        });
      },
      passed: (blockId: string) => passed.has(blockId),
      runEarlier,
    }),
    [data, lessonSlug, passed, passedKey, stageKey, runEarlier],
  );

  // Every exercise and debug block solved => lesson complete (sticky on the server).
  useEffect(() => {
    const ids = checkedBlockIds(stages);
    if (!ids.length || status === "completed") return;
    if (ids.every((id) => passed.has(id))) {
      void api
        .updateProgress(lessonSlug, "completed", "practice")
        .then((result) => setStatus(result.status))
        .catch(() => undefined);
    }
  }, [passed, stages, status, lessonSlug]);

  function runAllInSlide() {
    const buttons = slideRef.current?.querySelectorAll<HTMLButtonElement>("[data-code-cell] .code-cell-run");
    buttons?.forEach((button) => button.click()); // queued in order by the worker
  }

  useEffect(() => {
    setStageIndex(0);
    setLaunchError(null);
    if (data) {
      setStatus(data.progress.status);
      // Mark as in-progress on first view, without clobbering "completed".
      if (data.progress.status === "not_started") {
        void api.updateProgress(lessonSlug, "in_progress").catch(() => undefined);
      }
    }
  }, [data, lessonSlug]);

  async function handleLaunch() {
    setLaunching(true);
    setLaunchError(null);
    try {
      const result = await api.launchLesson(lessonSlug);
      window.open(result.url, "_blank", "noopener,noreferrer");
      setStatus((current) => (current === "completed" ? current : "in_progress"));
    } catch (cause) {
      if (cause instanceof ApiError) {
        setLaunchError(
          cause.code === "UPSTREAM_UNAVAILABLE"
            ? "The notebook service is not reachable right now. Your lesson progress is safe — try again once JupyterHub is available."
            : cause.message,
        );
      } else {
        setLaunchError("Could not open the lesson notebook.");
      }
    } finally {
      setLaunching(false);
    }
  }

  async function handleComplete() {
    const result = await api.updateProgress(lessonSlug, "completed", stages[stageIndex]?.key);
    setStatus(result.status);
    if (data?.navigation.next) {
      navigate(`/learn/${data.navigation.next}`);
    }
  }

  if (loading) return <Loading label="Loading lesson…" />;
  if (error) return <ErrorBox error={error} retry={reload} />;
  if (!data) return null;

  const current = stages[stageIndex];
  const progressPercent = stages.length ? Math.round(((stageIndex + 1) / stages.length) * 100) : 0;

  return (
    <div className="stack" style={{ gap: 20 }}>
      <nav className="small dim row" style={{ gap: 6 }}>
        <Link to="/learn">Learn</Link>
        <span>/</span>
        <span>{data.module.title}</span>
        <span>/</span>
        <span style={{ color: "var(--text)" }}>{data.title}</span>
      </nav>

      <header className="page-head" style={{ marginBottom: 0 }}>
        <div style={{ maxWidth: 700 }}>
          <div className="row" style={{ gap: 8, marginBottom: 8 }}>
            <Badge tone="accent">{data.module.title}</Badge>
            <Badge tone="neutral">{data.estimated_minutes} min</Badge>
            {status === "completed" && <Badge tone="green">Completed</Badge>}
            {status === "in_progress" && <Badge tone="amber">In progress</Badge>}
          </div>
          <h1>{data.title}</h1>
          <p className="lead">{data.objective}</p>
        </div>
        <div className="row" style={{ gap: 8 }}>
          {data.has_notebook_activity && (
            <button className="btn btn-primary" type="button" onClick={handleLaunch} disabled={launching}>
              {launching ? <span className="spinner" /> : null}
              {launching ? "Opening…" : "Open in Notebook"}
            </button>
          )}
        </div>
      </header>

      {launchError && <div className="notice notice-warn">{launchError}</div>}

      <RuntimeBanner />

      <div
        className="card"
        style={{ padding: 0, overflow: "hidden" }}
        ref={slideRef}
        onTouchStart={(e) => {
          if (isTypingTarget(e.target)) return;
          touchStart.current = { x: e.touches[0].clientX, y: e.touches[0].clientY };
        }}
        onTouchEnd={(e) => {
          const start = touchStart.current;
          touchStart.current = null;
          if (!start) return;
          const dx = e.changedTouches[0].clientX - start.x;
          const dy = e.changedTouches[0].clientY - start.y;
          if (Math.abs(dx) > 70 && Math.abs(dx) > 2 * Math.abs(dy)) goTo(stageIndex + (dx < 0 ? 1 : -1));
        }}
      >
        <div className="tabs" style={{ padding: "0 12px", marginBottom: 0 }}>
          {stages.map((stage, index) => (
            <button
              key={stage.key}
              type="button"
              className={`tab${index === stageIndex ? " active" : ""}`}
              onClick={() => goTo(index)}
            >
              {index + 1}. {stage.label}
            </button>
          ))}
        </div>
        <div className="slide-body slide-enter" key={current?.key ?? "none"}>
          <div className="slide-toolbar">
            <div className="slide-dots" aria-label="Lesson stages">
              {stages.map((stage, index) => (
                <button
                  key={stage.key}
                  type="button"
                  className={`slide-dot${index === stageIndex ? " is-active" : index < stageIndex ? " is-done" : ""}`}
                  aria-label={`${index + 1}. ${stage.label}`}
                  aria-current={index === stageIndex ? "step" : undefined}
                  onClick={() => goTo(index)}
                />
              ))}
            </div>
            <div className="row small dim" style={{ gap: 8 }}>
              <span>
                <span className="kbd">←</span> <span className="kbd">→</span> to move
              </span>
              {current?.blocks.some((b) => b.type === "code" && b.runnable !== false) && (
                <button className="btn btn-ghost btn-sm" type="button" onClick={runAllInSlide}>
                  ▶ Run all cells in this slide
                </button>
              )}
            </div>
          </div>
          <LessonContext.Provider value={lessonContext}>
            {current ? <StageView stage={current} /> : <div className="dim">No content yet.</div>}
            {current?.key === "practice" && data.exercises.length > 0 && (
              <InlinePractice exercises={data.exercises} />
            )}
          </LessonContext.Provider>
        </div>
        <div style={{ padding: "14px 22px", borderTop: "1px solid var(--border)" }}>
          <div className="spread">
            <button
              className="btn btn-ghost btn-sm"
              type="button"
              onClick={() => goTo(stageIndex - 1)}
              disabled={stageIndex === 0}
            >
              ← Back
            </button>
            <div className="row" style={{ gap: 8 }}>
              <span className="small dim">
                Stage {stageIndex + 1} of {stages.length}
              </span>
              {stageIndex < stages.length - 1 ? (
                <button
                  className="btn btn-primary btn-sm"
                  type="button"
                  onClick={() => goTo(stageIndex + 1)}
                >
                  Next →
                </button>
              ) : (
                <button className="btn btn-primary btn-sm" type="button" onClick={handleComplete}>
                  Mark complete
                </button>
              )}
            </div>
          </div>
          <div style={{ marginTop: 10 }}>
            <Progress percent={progressPercent} />
          </div>
        </div>
      </div>

      <div className="grid grid-2">
        <section className="card stack-sm">
          <h2 style={{ marginBottom: 6 }}>Takeaways</h2>
          <ul className="list-reset stack-sm">
            {(data.content.takeaways ?? []).map((item, index) => (
              <li key={index} className="takeaway">
                <span className="takeaway-dot">•</span>
                <span className="small">{item}</span>
              </li>
            ))}
          </ul>
        </section>

        <section className="card stack-sm">
          <h2 style={{ marginBottom: 6 }}>Continue with</h2>
          {data.datasets.length > 0 && (
            <div className="stack-sm">
              <span className="small dim">Datasets in this lesson</span>
              {data.datasets.map((dataset) => (
                <Link key={dataset.slug} to={`/datasets/${dataset.slug}`} className="row" style={{ gap: 8 }}>
                  <Badge tone="accent">{dataset.format ?? "data"}</Badge>
                  <span className="small">{dataset.title}</span>
                </Link>
              ))}
            </div>
          )}
          {data.exercises.length > 0 && (
            <div className="stack-sm" style={{ marginTop: 8 }}>
              <span className="small dim">Practise this</span>
              {data.exercises.map((exercise) => (
                <Link key={exercise.slug} to={`/practice/${exercise.slug}`} className="row" style={{ gap: 8 }}>
                  <Badge tone={difficultyTone(exercise.difficulty)}>{exercise.difficulty}</Badge>
                  <span className="small">{exercise.title}</span>
                </Link>
              ))}
            </div>
          )}
        </section>
      </div>

      <div className="spread">
        {data.navigation.previous ? (
          <Link to={`/learn/${data.navigation.previous}`} className="btn btn-ghost">
            ← Previous lesson
          </Link>
        ) : (
          <span />
        )}
        {data.navigation.next && (
          <Link to={`/learn/${data.navigation.next}`} className="btn">
            Next lesson →
          </Link>
        )}
      </div>
    </div>
  );
}

/** Practice stage: solve the lesson's exercises right here (sandbox, compact). */
function InlinePractice({ exercises }: { exercises: { slug: string; title: string }[] }) {
  const [open, setOpen] = useState(exercises[0].slug);
  const exercise = useAsync(() => api.exercise(open), [open]);
  return (
    <section className="stack" style={{ marginTop: 18 }}>
      <div className="spread" style={{ flexWrap: "wrap", gap: 8 }}>
        <h2 style={{ margin: 0, fontSize: 16 }}>Try it here</h2>
        {exercises.length > 1 && (
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            {exercises.map((item) => (
              <button
                key={item.slug}
                type="button"
                className={`btn btn-sm${item.slug === open ? " is-on" : " btn-ghost"}`}
                onClick={() => setOpen(item.slug)}
              >
                {item.title}
              </button>
            ))}
          </div>
        )}
      </div>
      {exercise.loading && <Loading label="Loading exercise…" />}
      {exercise.error && <ErrorBox error={exercise.error} retry={exercise.reload} />}
      {exercise.data && (
        <div className="stack-sm">
          <div>
            <strong>{exercise.data.title}</strong>{" "}
            <Badge tone={difficultyTone(exercise.data.difficulty)}>{exercise.data.difficulty}</Badge>
          </div>
          <div className="small muted">{exercise.data.objective}</div>
          <PracticeSandbox key={exercise.data.slug} exercise={exercise.data} compact />
        </div>
      )}
    </section>
  );
}
