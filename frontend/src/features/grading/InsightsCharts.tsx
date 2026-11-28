/**
 * Class Insights charts (Recharts, lazy chunk). Every chart drills down:
 * score bins list their students, criteria list the weakest students, scatter
 * points open the student, and the heatmap shows book-track progress per chapter.
 */
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";
import { api } from "../../api/client";
import type { CourseInsights } from "../../api/types";
import { useAsync } from "../../app/useAsync";
import { ErrorBox, Loading } from "../../components/ui";
import { VIZ } from "./LearnerCharts";

const STATUS_LATE = "#c26f00"; // warning status, always labelled "Late"
const axisProps = { stroke: VIZ.axis, fontSize: 11, tickLine: false, axisLine: { stroke: VIZ.grid } } as const;
const tip = {
  contentStyle: { borderRadius: 10, border: "1px solid #ececf1", boxShadow: "0 8px 24px rgba(8,15,52,0.08)", fontSize: 12 },
  cursor: { fill: "rgba(42,120,214,0.06)" },
};

function Panel({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="card stack-sm">
      <div className="spread" style={{ gap: 8, flexWrap: "wrap" }}>
        <h2 style={{ fontSize: 16, margin: 0 }}>{title}</h2>
        {hint && <span className="small dim">{hint}</span>}
      </div>
      {children}
    </section>
  );
}

function StudentList({ title, rows, courseId }: { title: string; rows: { user_id: string; name: string; percent: number | null }[]; courseId: string }) {
  const navigate = useNavigate();
  return (
    <div className="heatmap-detail">
      <strong className="small">{title}</strong>
      {rows.length === 0 ? (
        <div className="small dim">Nobody here.</div>
      ) : (
        <div className="row" style={{ gap: 6, flexWrap: "wrap", marginTop: 4 }}>
          {rows.map((r) => (
            <button
              key={r.user_id}
              className="btn btn-ghost btn-sm"
              type="button"
              onClick={() => navigate(`/teaching/courses/${courseId}/students/${r.user_id}`)}
            >
              {r.name} {r.percent !== null && <span className="dim">· {r.percent}%</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export default function InsightsCharts({ courseId }: { courseId: string }) {
  const navigate = useNavigate();
  const [assignmentId, setAssignmentId] = useState("");
  const insights = useAsync(() => api.courseInsights(courseId, assignmentId || undefined), [courseId, assignmentId]);
  const [bin, setBin] = useState<number | null>(null);
  const [criterion, setCriterion] = useState<string | null>(null);
  const data: CourseInsights | null = insights.data;

  const bins = useMemo(() => {
    const out = Array.from({ length: 10 }, (_, i) => ({
      label: i === 9 ? "90–100" : `${i * 10}–${i * 10 + 9}`,
      index: i,
      count: 0,
      students: [] as CourseInsights["scores"],
    }));
    for (const s of data?.scores ?? []) {
      const i = Math.min(9, Math.floor(s.percent / 10));
      out[i].count += 1;
      out[i].students.push(s);
    }
    return out;
  }, [data]);

  if (insights.loading && !data) return <Loading label="Loading insights…" />;
  if (insights.error) return <ErrorBox error={insights.error} retry={insights.reload} />;
  if (!data) return null;

  const funnel = [
    { stage: "Assigned", value: data.funnel.assigned },
    { stage: "Submitted", value: data.funnel.submitted },
    { stage: "Graded", value: data.funnel.graded },
    { stage: "Returned", value: data.funnel.returned },
  ];
  const timeline = data.timeline.map((t) => ({ ...t, label: t.date.slice(5) }));
  const dueLabels = data.due_dates.map((d) => ({ ...d, label: d.due_at.slice(5, 10) })).filter((d) => timeline.some((t) => t.label === d.label));
  const scatter = data.students.filter((s) => s.average_percent !== null || s.lesson_completion > 0);
  const selectedCriterion = data.criteria.find((c) => c.key === criterion);
  const modules = data.book_progress.modules;

  return (
    <div className="stack" style={{ gap: 18 }}>
      <div className="row" style={{ gap: 10, flexWrap: "wrap" }}>
        <label className="row small" style={{ gap: 8 }}>
          <span className="label" style={{ margin: 0 }}>Assignment</span>
          <select
            className="select"
            style={{ minWidth: 240 }}
            value={assignmentId}
            onChange={(e) => {
              setAssignmentId(e.target.value);
              setBin(null);
              setCriterion(null);
            }}
          >
            <option value="">All assignments</option>
            {data.assignments.map((a) => (
              <option key={a.id} value={a.id}>
                {a.title}
              </option>
            ))}
          </select>
        </label>
        {insights.loading && <span className="small dim">Updating…</span>}
      </div>

      <div className="grid grid-2">
        <Panel title="Score distribution" hint="Click a bar to list those students">
          {data.scores.length === 0 ? (
            <span className="small dim">No returned grades yet.</span>
          ) : (
            <>
              <div style={{ height: 220 }}>
                <ResponsiveContainer>
                  <BarChart
                    data={bins}
                    margin={{ top: 8, right: 8, left: -20, bottom: 0 }}
                    barCategoryGap={2}
                    onClick={(s) => s?.activeTooltipIndex !== undefined && setBin(Number(s.activeTooltipIndex))}
                  >
                    <CartesianGrid stroke={VIZ.grid} vertical={false} />
                    <XAxis dataKey="label" {...axisProps} interval={0} fontSize={10} />
                    <YAxis allowDecimals={false} {...axisProps} />
                    <Tooltip {...tip} formatter={(v: number) => [v, "Students"]} labelFormatter={(l) => `${l}%`} />
                    <Bar isAnimationActive={false} dataKey="count" radius={[4, 4, 0, 0]} style={{ cursor: "pointer" }}>
                      {bins.map((b) => (
                        <Cell key={b.index} fill={bin === b.index ? "#1a56a3" : VIZ.s1} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
              {bin !== null && (
                <StudentList
                  title={`Scored ${bins[bin].label}%`}
                  rows={bins[bin].students.map((s) => ({ user_id: s.user_id, name: s.name, percent: s.percent }))}
                  courseId={courseId}
                />
              )}
            </>
          )}
        </Panel>

        <Panel title="Completion funnel" hint={assignmentId ? "Selected assignment" : "All assignments"}>
          <div style={{ height: 220 }}>
            <ResponsiveContainer>
              <BarChart data={funnel} layout="vertical" margin={{ top: 4, right: 40, left: 8, bottom: 4 }} barCategoryGap={8}>
                <CartesianGrid stroke={VIZ.grid} horizontal={false} />
                <XAxis type="number" allowDecimals={false} {...axisProps} />
                <YAxis type="category" dataKey="stage" width={80} {...axisProps} />
                <Tooltip
                  {...tip}
                  formatter={(v: number) => [
                    `${v}${data.funnel.assigned ? ` (${Math.round((v / data.funnel.assigned) * 100)}%)` : ""}`,
                    "Count",
                  ]}
                />
                <Bar isAnimationActive={false} dataKey="value" fill={VIZ.s1} radius={[0, 4, 4, 0]} label={{ position: "right", fontSize: 11, fill: VIZ.axis }} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Panel>
      </div>

      <Panel title="Submissions over time" hint="Dashed lines are due dates">
        {timeline.length === 0 ? (
          <span className="small dim">No submissions yet.</span>
        ) : (
          <div style={{ height: 230 }}>
            <ResponsiveContainer>
              <BarChart data={timeline} margin={{ top: 16, right: 12, left: -20, bottom: 0 }}>
                <CartesianGrid stroke={VIZ.grid} vertical={false} />
                <XAxis dataKey="label" {...axisProps} />
                <YAxis allowDecimals={false} {...axisProps} />
                <Tooltip {...tip} />
                <Legend iconType="circle" wrapperStyle={{ fontSize: 12 }} />
                <Bar isAnimationActive={false} name="On time" dataKey="on_time" stackId="s" fill={VIZ.s1} />
                <Bar isAnimationActive={false} name="Late" dataKey="late" stackId="s" fill={STATUS_LATE} radius={[4, 4, 0, 0]} />
                {dueLabels.map((d) => (
                  <ReferenceLine key={d.assignment_id} x={d.label} stroke={VIZ.axis} strokeDasharray="4 4" label={{ value: `due: ${d.title}`, fontSize: 10, fill: VIZ.axis, position: "top" }} />
                ))}
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
      </Panel>

      <div className="grid grid-2">
        <Panel title="Criterion mastery" hint="Click a criterion for its weakest students">
          {data.criteria.length === 0 ? (
            <span className="small dim">No graded rubric work yet.</span>
          ) : (
            <>
              <div style={{ height: Math.max(160, data.criteria.length * 34 + 30) }}>
                <ResponsiveContainer>
                  <BarChart
                    data={data.criteria.map((c) => ({ ...c, value: c.average_percent ?? 0 }))}
                    layout="vertical"
                    margin={{ top: 4, right: 40, left: 8, bottom: 4 }}
                    onClick={(s) => {
                      const row = data.criteria[s?.activeTooltipIndex ?? -1];
                      if (row) setCriterion(row.key);
                    }}
                  >
                    <CartesianGrid stroke={VIZ.grid} horizontal={false} />
                    <XAxis type="number" domain={[0, 100]} unit="%" {...axisProps} />
                    <YAxis type="category" dataKey="label" width={150} {...axisProps} />
                    <Tooltip {...tip} formatter={(v: number) => [`${v}%`, "Class average"]} />
                    <Bar isAnimationActive={false} dataKey="value" radius={[0, 4, 4, 0]} style={{ cursor: "pointer" }} label={{ position: "right", fontSize: 11, fill: VIZ.axis, formatter: (v: number) => `${v}%` }}>
                      {data.criteria.map((c) => (
                        <Cell key={c.key} fill={criterion === c.key ? "#1a56a3" : VIZ.s1} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
              {selectedCriterion && (
                <StudentList title={`Weakest on “${selectedCriterion.label}”`} rows={selectedCriterion.weakest} courseId={courseId} />
              )}
            </>
          )}
        </Panel>

        <Panel title="Scores vs lesson completion" hint="Click a student to open their record">
          {scatter.length === 0 ? (
            <span className="small dim">Students appear once they complete lessons or receive grades.</span>
          ) : (
            <div style={{ height: 260 }}>
              <ResponsiveContainer>
                <ScatterChart margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                  <CartesianGrid stroke={VIZ.grid} />
                  <XAxis type="number" dataKey="lesson_completion" name="Lessons completed" unit="%" domain={[0, 100]} {...axisProps} />
                  <YAxis type="number" dataKey="average_percent" name="Average score" unit="%" domain={[0, 100]} {...axisProps} />
                  <ZAxis range={[70, 70]} />
                  <Tooltip
                    {...tip}
                    cursor={{ strokeDasharray: "3 3" }}
                    content={({ payload }) => {
                      const p = payload?.[0]?.payload as CourseInsights["students"][number] | undefined;
                      if (!p) return null;
                      return (
                        <div className="chart-tip">
                          <strong>{p.name}</strong>
                          <div>Average {p.average_percent ?? "—"}% · {p.lessons_completed} lessons · {p.practice_solved} solved</div>
                        </div>
                      );
                    }}
                  />
                  <Scatter isAnimationActive={false}
                    data={scatter.map((s) => ({ ...s, average_percent: s.average_percent ?? 0 }))}
                    fill={VIZ.s1}
                    stroke="#fff"
                    strokeWidth={2}
                    style={{ cursor: "pointer" }}
                    onClick={(p: { user_id?: string }) => p?.user_id && navigate(`/teaching/courses/${courseId}/students/${p.user_id}`)}
                  />
                </ScatterChart>
              </ResponsiveContainer>
            </div>
          )}
        </Panel>
      </div>

      {modules.length > 0 && (
        <Panel title="Book-track progress" hint="Share of each chapter's lessons completed">
          <div className="table-wrap">
            <table className="data insight-heat">
              <thead>
                <tr>
                  <th>Student</th>
                  {modules.map((m) => (
                    <th key={m.slug} title={m.title} style={{ textAlign: "center" }}>
                      {m.title.match(/^(Ch \d+|Appendix \w)/)?.[0] ?? m.title.slice(0, 8)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.book_progress.students.map((s) => (
                  <tr key={s.user_id}>
                    <td>{s.name}</td>
                    {modules.map((m) => {
                      const pct = s.percent[m.slug] ?? 0;
                      const level = pct === 0 ? 0 : Math.min(5, 1 + Math.floor(pct / 25));
                      return (
                        <td
                          key={m.slug}
                          className="heat"
                          style={{ background: VIZ.ramp[level], color: level >= 4 ? "#fff" : undefined }}
                          title={`${s.name} · ${m.title}: ${pct}%`}
                        >
                          {pct ? `${pct}%` : ""}
                        </td>
                      );
                    })}
                  </tr>
                ))}
                {data.book_progress.students.length === 0 && (
                  <tr>
                    <td colSpan={modules.length + 1}>No students enrolled.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </Panel>
      )}
    </div>
  );
}
