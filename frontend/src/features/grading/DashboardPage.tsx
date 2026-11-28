import { Suspense, lazy, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { StudentDashboard } from "../../api/types";
import { useAsync } from "../../app/useAsync";
import {
  Badge,
  Empty,
  ErrorBox,
  Loading,
  Progress,
  formatDate,
  formatNumber,
} from "../../components/ui";

const LearnerCharts = lazy(() => import("./LearnerCharts"));

function formatDuration(seconds: number): string {
  if (!seconds) return "0m";
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.round((seconds % 3600) / 60);
  return hours ? `${hours}h ${minutes}m` : `${minutes}m`;
}

function statusTone(status: string): "green" | "amber" | "neutral" | "red" {
  if (status === "graded") return "green";
  if (status === "submitted") return "amber";
  if (status === "returned") return "red";
  return "neutral";
}

export function DashboardPage() {
  const courses = useAsync(() => api.courses(), []);
  const [courseId, setCourseId] = useState("");

  // Progress is a student view: only classes where I am a student.
  const studentCourses = (courses.data?.courses ?? []).filter((c) => c.role_in_course === "student");

  useEffect(() => {
    if (!courseId && studentCourses.length) {
      setCourseId(studentCourses[0].id);
    }
  }, [courseId, studentCourses]);

  const dashboard = useAsync(
    () => api.myDashboard(courseId || undefined),
    [courseId],
  );
  const grades = useAsync(() => api.myGrades(courseId || undefined), [courseId]);
  const learning = useAsync(() => api.myLearning(), []);

  if (courses.loading) return <Loading label="Loading your courses…" />;
  if (courses.error) return <ErrorBox error={courses.error} retry={courses.reload} />;

  const course = studentCourses.find((item) => item.id === courseId);
  const data: StudentDashboard | null = dashboard.data;

  return (
    <div className="stack" style={{ gap: 22 }}>
      <header className="page-head" style={{ marginBottom: 0 }}>
        <div style={{ maxWidth: 680 }}>
          <h1>My progress</h1>
          <p className="lead" style={{ marginBottom: 0 }}>
            Your learning activity, streaks, book progress and practice — plus scores for each class.
          </p>
        </div>
        <select
          className="select"
          style={{ maxWidth: 320 }}
          value={courseId}
          onChange={(event) => setCourseId(event.target.value)}
        >
          {studentCourses.map((item) => (
            <option key={item.id} value={item.id}>
              {item.code} — {item.name}
            </option>
          ))}
        </select>
      </header>

      {learning.loading && <Loading label="Loading your learning activity…" />}
      {learning.error && <ErrorBox error={learning.error} retry={learning.reload} />}
      {learning.data && (
        <Suspense fallback={<Loading label="Loading charts…" />}>
          <LearnerCharts data={learning.data} criteria={dashboard.data?.criteria ?? []} />
        </Suspense>
      )}

      {studentCourses.length > 0 && (
        <h2 style={{ fontSize: 18, margin: "8px 0 0" }}>Class: {course ? course.name : ""}</h2>
      )}
      {dashboard.loading && <Loading label="Loading dashboard…" />}
      {dashboard.error && <ErrorBox error={dashboard.error} retry={dashboard.reload} />}

      {data && !data.course_id && (
        <Empty title="No class yet">Join a class to see assignment scores here. Your lessons and practice are tracked above.</Empty>
      )}

      {data && data.course_id && (
        <>
          <div className="grid grid-3">
            <div className="card kpi">
              <span className="kpi-label">Assignments submitted</span>
              <span className="kpi-value">
                {data.completion.submitted}
                <span className="small dim" style={{ fontWeight: 500 }}>
                  {" "}/ {data.completion.assigned}
                </span>
              </span>
              <Progress
                percent={
                  data.completion.assigned
                    ? Math.round((data.completion.submitted / data.completion.assigned) * 100)
                    : 0
                }
              />
            </div>
            <div className="card kpi">
              <span className="kpi-label">Average score</span>
              <span className="kpi-value">{data.scores.average ?? "—"}</span>
              <span className="small dim">Best {data.scores.best ?? "—"}</span>
            </div>
            <div className="card kpi">
              <span className="kpi-label">Time on task</span>
              <span className="kpi-value">{formatDuration(data.time_on_task_seconds)}</span>
              <span className="small dim">
                {data.late_count} late · {data.ungraded_count} ungraded
              </span>
            </div>
          </div>

          <section className="card">
            <div className="spread" style={{ marginBottom: 10 }}>
              <h2 style={{ fontSize: 16 }}>Assignments</h2>
              {course && <Badge tone="neutral">{course.term}</Badge>}
            </div>
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr>
                    <th>Assignment</th>
                    <th>Status</th>
                    <th>Score</th>
                    <th>Max</th>
                    <th>Due</th>
                  </tr>
                </thead>
                <tbody>
                  {data.assignments.map((assignment) => (
                    <tr key={assignment.id}>
                      <td>{assignment.title}</td>
                      <td>
                        <Badge tone={statusTone(assignment.status)}>{assignment.status}</Badge>
                        {assignment.is_late && <Badge tone="red">late</Badge>}
                      </td>
                      <td>{assignment.final_score ?? "—"}</td>
                      <td>{formatNumber(assignment.max_points)}</td>
                      <td>{formatDate(assignment.due_at)}</td>
                    </tr>
                  ))}
                  {data.assignments.length === 0 && (
                    <tr>
                      <td colSpan={5}>No published assignments yet.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          <section className="card">
            <h2 style={{ fontSize: 16, marginBottom: 10 }}>Published grades</h2>
            <div className="table-wrap">
              <table className="data">
                <thead>
                  <tr>
                    <th>Assignment</th>
                    <th>Attempt</th>
                    <th>Score</th>
                    <th>Late</th>
                    <th>Published</th>
                    <th>Revision</th>
                  </tr>
                </thead>
                <tbody>
                  {(grades.data?.grades ?? []).map((grade) => (
                    <tr key={`${grade.submission_id}-${grade.assignment_id}`}>
                      <td>{grade.assignment_title}</td>
                      <td>{grade.attempt_number}</td>
                      <td>
                        {grade.final_score ?? "—"} / {grade.max_points}
                      </td>
                      <td>{grade.is_late ? "yes" : "no"}</td>
                      <td>{formatDate(grade.published_at)}</td>
                      <td>{grade.revision ?? "—"}</td>
                    </tr>
                  ))}
                  {(grades.data?.grades ?? []).length === 0 && (
                    <tr>
                      <td colSpan={6}>No published grades yet.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
