/**
 * Learner dashboard charts (Recharts). Loaded lazily from DashboardPage so the
 * charting library never lands in the main bundle.
 *
 * Palette (validated reference palette, light surface): blue #2a78d6 for the
 * primary measure, aqua #1baf7a / orange #eb6834 where two identities are
 * compared, a single-hue blue ramp for magnitude (activity calendar).
 */
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  PolarAngleAxis,
  PolarGrid,
  PolarRadiusAxis,
  Radar,
  RadarChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { LearnerDashboard, StudentDashboard } from "../../api/types";

export const VIZ = {
  s1: "#2a78d6",
  s2: "#eb6834",
  s3: "#1baf7a",
  grid: "#e3e3ea",
  axis: "#6b6b6b",
  ramp: ["#ebeef5", "#cfe0f6", "#9cc2ee", "#5f9de3", "#2a78d6", "#1a56a3"],
};

const axisProps = { stroke: VIZ.axis, fontSize: 11, tickLine: false, axisLine: { stroke: VIZ.grid } } as const;

function tooltipStyle() {
  return {
    contentStyle: {
      borderRadius: 10,
      border: "1px solid #ececf1",
      boxShadow: "0 8px 24px rgba(8,15,52,0.08)",
      fontSize: 12,
    },
    cursor: { fill: "rgba(42,120,214,0.06)", stroke: VIZ.grid },
  };
}

function Kpi({ label, value, sub }: { label: string; value: string | number; sub?: string }) {
  return (
    <div className="card kpi">
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{value}</span>
      {sub && <span className="small dim">{sub}</span>}
    </div>
  );
}

export function LearnerKpis({ data }: { data: LearnerDashboard }) {
  const k = data.kpis;
  return (
    <div className="grid kpi-grid">
      <Kpi label="Lessons completed" value={k.lessons_completed} sub={`of ${k.lessons_total}`} />
      <Kpi
        label="Problems solved"
        value={k.problems_solved}
        sub={k.acceptance_rate !== null ? `${Math.round(k.acceptance_rate * 100)}% of submissions accepted` : `${k.problems_attempted} attempted`}
      />
      <Kpi label="Current streak" value={`${k.current_streak} day${k.current_streak === 1 ? "" : "s"}`} sub={`Longest ${k.longest_streak}`} />
      <Kpi label="This week" value={`${k.minutes_this_week} min`} sub={`${k.active_days_30} active days in the last 30`} />
      <Kpi label="Average score" value={k.average_score !== null ? `${k.average_score}%` : "—"} sub="returned assignments" />
    </div>
  );
}

/** GitHub-style activity calendar for the last 40 weeks; click a day for details. */
export function ActivityCalendar({ data }: { data: LearnerDashboard }) {
  const [selected, setSelected] = useState<string | null>(null);
  const byDate = useMemo(() => new Map(data.activity.map((d) => [d.date, d])), [data.activity]);
  const weeks = useMemo(() => {
    const today = new Date();
    today.setUTCHours(0, 0, 0, 0);
    const start = new Date(today);
    start.setUTCDate(start.getUTCDate() - 7 * 39 - ((today.getUTCDay() + 6) % 7));
    const cols: { date: string; future: boolean }[][] = [];
    for (let w = 0; w < 40; w++) {
      const col = [];
      for (let d = 0; d < 7; d++) {
        const day = new Date(start);
        day.setUTCDate(start.getUTCDate() + w * 7 + d);
        col.push({ date: day.toISOString().slice(0, 10), future: day > today });
      }
      cols.push(col);
    }
    return cols;
  }, []);
  const max = Math.max(1, ...data.activity.map((d) => d.count));
  const level = (count: number) => (count <= 0 ? 0 : Math.min(5, 1 + Math.floor((count / max) * 4.999)));
  const detail = selected ? byDate.get(selected) : undefined;
  const total = data.activity.reduce((sum, d) => sum + d.count, 0);

  return (
    <section className="card stack-sm">
      <div className="spread">
        <h2 style={{ fontSize: 16, margin: 0 }}>Activity</h2>
        <span className="small dim">{total} interactions in the last year</span>
      </div>
      <div className="heatmap" role="grid" aria-label="Activity calendar, last 40 weeks">
        {weeks.map((col, w) => (
          <div key={w} className="heatmap-col" role="row">
            {col.map(({ date, future }) => {
              const entry = byDate.get(date);
              const count = entry?.count ?? 0;
              return (
                <button
                  key={date}
                  type="button"
                  role="gridcell"
                  className={`heatmap-cell${selected === date ? " is-selected" : ""}`}
                  style={{ background: future ? "transparent" : VIZ.ramp[level(count)] }}
                  disabled={future}
                  title={`${date}: ${count} interaction${count === 1 ? "" : "s"}`}
                  aria-label={`${date}: ${count} interactions`}
                  onClick={() => setSelected(selected === date ? null : date)}
                />
              );
            })}
          </div>
        ))}
      </div>
      <div className="row small dim" style={{ gap: 6, justifyContent: "flex-end" }}>
        Less
        {VIZ.ramp.map((color) => (
          <span key={color} className="heatmap-cell heatmap-legend" style={{ background: color }} />
        ))}
        More
      </div>
      {selected && (
        <div className="heatmap-detail">
          <strong>{new Date(`${selected}T00:00:00Z`).toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric", timeZone: "UTC" })}</strong>
          {detail ? (
            <>
              <div className="small">
                {detail.runs} cells run · {detail.checks_passed} checks passed · {detail.practice} practice submissions ·{" "}
                {detail.completed} lessons completed
              </div>
              {detail.items.length > 0 && (
                <ul className="small" style={{ margin: "4px 0 0", paddingLeft: 18 }}>
                  {detail.items.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              )}
            </>
          ) : (
            <div className="small dim">No activity on this day.</div>
          )}
        </div>
      )}
    </section>
  );
}

export function TimeOnTask({ data }: { data: LearnerDashboard }) {
  const rows = data.time_per_week.map((w) => ({
    ...w,
    label: new Date(`${w.week}T00:00:00Z`).toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" }),
  }));
  return (
    <section className="card stack-sm">
      <h2 style={{ fontSize: 16, margin: 0 }}>Minutes of study per week</h2>
      <div style={{ height: 200 }}>
        <ResponsiveContainer>
          <AreaChart data={rows} margin={{ top: 8, right: 8, left: -18, bottom: 0 }}>
            <defs>
              <linearGradient id="tot" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor={VIZ.s1} stopOpacity={0.28} />
                <stop offset="100%" stopColor={VIZ.s1} stopOpacity={0.02} />
              </linearGradient>
            </defs>
            <CartesianGrid stroke={VIZ.grid} vertical={false} />
            <XAxis dataKey="label" {...axisProps} />
            <YAxis allowDecimals={false} {...axisProps} />
            <Tooltip {...tooltipStyle()} formatter={(v: number) => [`${v} min`, "Study time"]} labelFormatter={(l) => `Week of ${l}`} />
            <Area isAnimationActive={false} type="monotone" dataKey="minutes" stroke={VIZ.s1} strokeWidth={2} fill="url(#tot)" activeDot={{ r: 5 }} />
          </AreaChart>
        </ResponsiveContainer>
      </div>
    </section>
  );
}

export function CurriculumProgress({ data, path }: { data: LearnerDashboard; path: string }) {
  const navigate = useNavigate();
  const rows = data.modules
    .filter((m) => m.path_slug === path)
    .map((m) => ({
      ...m,
      short: m.title.replace(/^Ch\s*/, "").replace(/^Appendix\s*/, "App. ").slice(0, 34),
      done: m.completed,
      remaining: m.total - m.completed,
    }));
  if (!rows.length) return null;
  const title = rows[0].path_title;
  return (
    <section className="card stack-sm">
      <div className="spread">
        <h2 style={{ fontSize: 16, margin: 0 }}>{title}</h2>
        <span className="small dim">Click a chapter to continue where you left off</span>
      </div>
      <div style={{ height: Math.max(160, rows.length * 30 + 40) }}>
        <ResponsiveContainer>
          <BarChart
            data={rows}
            layout="vertical"
            margin={{ top: 4, right: 16, left: 8, bottom: 4 }}
            barCategoryGap={6}
            onClick={(state) => {
              const row = rows[state?.activeTooltipIndex ?? -1];
              if (row?.next_lesson) navigate(`/learn/${row.next_lesson}`);
            }}
          >
            <CartesianGrid stroke={VIZ.grid} horizontal={false} />
            <XAxis type="number" allowDecimals={false} {...axisProps} />
            <YAxis type="category" dataKey="short" width={190} {...axisProps} />
            <Tooltip
              {...tooltipStyle()}
              formatter={(value: number, name: string) => [value, name === "done" ? "Completed lessons" : "Remaining"]}
            />
            <Legend formatter={(v) => (v === "done" ? "Completed" : "Remaining")} iconType="circle" wrapperStyle={{ fontSize: 12 }} />
            <Bar isAnimationActive={false} dataKey="done" stackId="a" fill={VIZ.s1} radius={[4, 0, 0, 4]} style={{ cursor: "pointer" }} />
            <Bar isAnimationActive={false} dataKey="remaining" stackId="a" fill="#dfe3ea" radius={[0, 4, 4, 0]} style={{ cursor: "pointer" }} />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </section>
  );
}

export function PracticeByTopic({ data }: { data: LearnerDashboard }) {
  const navigate = useNavigate();
  const rows = data.practice
    .filter((p) => p.attempted > 0 || p.topic.startsWith("Book"))
    .map((p) => ({
      ...p,
      short: p.topic.replace("Book ", ""),
      tried: p.attempted - p.solved,
      untouched: p.total - p.attempted,
    }));
  return (
    <section className="card stack-sm">
      <div className="spread">
        <h2 style={{ fontSize: 16, margin: 0 }}>Practice by topic</h2>
        <span className="small dim">Click a topic to open its problems</span>
      </div>
      {rows.length === 0 ? (
        <span className="small dim">Solve a practice problem to see your progress here.</span>
      ) : (
        <div style={{ height: Math.max(180, rows.length * 28 + 50) }}>
          <ResponsiveContainer>
            <BarChart
              data={rows}
              layout="vertical"
              margin={{ top: 4, right: 16, left: 8, bottom: 4 }}
              barCategoryGap={6}
              onClick={(state) => {
                const row = rows[state?.activeTooltipIndex ?? -1];
                if (row) navigate(`/practice?topic=${encodeURIComponent(row.topic)}`);
              }}
            >
              <CartesianGrid stroke={VIZ.grid} horizontal={false} />
              <XAxis type="number" allowDecimals={false} {...axisProps} />
              <YAxis type="category" dataKey="short" width={190} {...axisProps} />
              <Tooltip {...tooltipStyle()} />
              <Legend iconType="circle" wrapperStyle={{ fontSize: 12 }} />
              <Bar isAnimationActive={false} name="Solved" dataKey="solved" stackId="p" fill={VIZ.s3} style={{ cursor: "pointer" }} />
              <Bar isAnimationActive={false} name="Attempted" dataKey="tried" stackId="p" fill={VIZ.s2} style={{ cursor: "pointer" }} />
              <Bar isAnimationActive={false} name="Not started" dataKey="untouched" stackId="p" fill="#dfe3ea" radius={[0, 4, 4, 0]} style={{ cursor: "pointer" }} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      )}
    </section>
  );
}

export function ScoreTrend({ data }: { data: LearnerDashboard }) {
  const rows = data.score_trend.map((s) => ({
    ...s,
    label: new Date(s.date).toLocaleDateString(undefined, { month: "short", day: "numeric" }),
  }));
  return (
    <section className="card stack-sm">
      <h2 style={{ fontSize: 16, margin: 0 }}>Assignment scores</h2>
      {rows.length === 0 ? (
        <span className="small dim">Returned assignment scores will appear here.</span>
      ) : (
        <div style={{ height: 220 }}>
          <ResponsiveContainer>
            <LineChart data={rows} margin={{ top: 8, right: 12, left: -18, bottom: 0 }}>
              <CartesianGrid stroke={VIZ.grid} vertical={false} />
              <XAxis dataKey="label" {...axisProps} />
              <YAxis domain={[0, 100]} unit="%" {...axisProps} />
              <ReferenceLine y={data.kpis.average_score ?? undefined} stroke={VIZ.axis} strokeDasharray="4 4" label={{ value: "your average", fontSize: 10, fill: VIZ.axis, position: "insideTopRight" }} />
              <Tooltip
                {...tooltipStyle()}
                formatter={(v: number) => [`${v}%`, "Score"]}
                labelFormatter={(_l, payload) => payload?.[0]?.payload?.title ?? ""}
              />
              <Line isAnimationActive={false} type="monotone" dataKey="percent" stroke={VIZ.s1} strokeWidth={2} dot={{ r: 4, strokeWidth: 2, fill: "#fff" }} activeDot={{ r: 6 }} />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
    </section>
  );
}

export function RubricRadar({ criteria }: { criteria: StudentDashboard["criteria"] }) {
  const rows = criteria.map((c) => ({ label: c.label, percent: c.percent ?? 0 }));
  return (
    <section className="card stack-sm">
      <h2 style={{ fontSize: 16, margin: 0 }}>Rubric mastery</h2>
      {rows.length < 3 ? (
        <div className="stack-sm">
          {rows.length === 0 && <span className="small dim">No graded rubric work yet.</span>}
          {rows.map((r) => (
            <div key={r.label} className="spread small">
              <span>{r.label}</span>
              <strong>{r.percent}%</strong>
            </div>
          ))}
        </div>
      ) : (
        <div style={{ height: 260 }}>
          <ResponsiveContainer>
            <RadarChart data={rows} outerRadius="72%">
              <PolarGrid stroke={VIZ.grid} />
              <PolarAngleAxis dataKey="label" tick={{ fontSize: 11, fill: VIZ.axis }} />
              <PolarRadiusAxis domain={[0, 100]} tick={{ fontSize: 10, fill: VIZ.axis }} angle={90} />
              <Tooltip {...tooltipStyle()} formatter={(v: number) => [`${v}%`, "Mastery"]} />
              <Radar isAnimationActive={false} dataKey="percent" stroke={VIZ.s1} strokeWidth={2} fill={VIZ.s1} fillOpacity={0.18} />
            </RadarChart>
          </ResponsiveContainer>
        </div>
      )}
    </section>
  );
}

export default function LearnerCharts({
  data,
  criteria,
}: {
  data: LearnerDashboard;
  criteria: StudentDashboard["criteria"];
}) {
  const navigate = useNavigate();
  return (
    <div className="stack" style={{ gap: 18 }}>
      <LearnerKpis data={data} />
      {(data.next_lesson || data.weakest_topics.length > 0) && (
        <div className="card next-up">
          {data.next_lesson && (
            <div>
              <span className="small dim">Up next in the book track</span>
              <div>
                <strong>{data.next_lesson.title}</strong> <span className="small dim">· {data.next_lesson.module}</span>
              </div>
            </div>
          )}
          {data.weakest_topics.length > 0 && (
            <div className="small">Worth revisiting: {data.weakest_topics.map((t) => t.replace("Book ", "")).join(", ")}</div>
          )}
          {data.next_lesson && (
            <button className="btn btn-primary btn-sm" type="button" onClick={() => navigate(`/learn/${data.next_lesson!.slug}`)}>
              Continue →
            </button>
          )}
        </div>
      )}
      <ActivityCalendar data={data} />
      <div className="grid grid-2">
        <TimeOnTask data={data} />
        <ScoreTrend data={data} />
      </div>
      <CurriculumProgress data={data} path="book-track" />
      <div className="grid grid-2">
        <PracticeByTopic data={data} />
        <RubricRadar criteria={criteria} />
      </div>
      <CurriculumProgress data={data} path="data-analysis" />
    </div>
  );
}
