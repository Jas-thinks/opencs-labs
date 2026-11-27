import { Link } from "react-router-dom";
import { api } from "../../api/client";
import type { CourseOut } from "../../api/types";
import { useAuth } from "../../app/AuthContext";
import { useAsync } from "../../app/useAsync";
import { Empty, ErrorBox, Loading } from "../../components/ui";
import { formatDateTime, relativeTime } from "../../components/kit";
import { initials } from "../../lib/name";
import {
  ClassList,
  CourseProgressCard,
  HeroStars,
  PathProgressChart,
  StatCard,
  inProgressLessons,
} from "./HomeWidgets";

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

export function StudentHome() {
  const { user } = useAuth();
  const home = useAsync(() => api.studentHome(), []);
  const paths = useAsync(() => api.paths(), []);
  const practice = useAsync(() => api.practiceProgress(), []);
  const courses = useAsync(() => api.courses(), []);

  if (home.loading || paths.loading || practice.loading || courses.loading) {
    return <Loading label="Loading your home…" />;
  }
  if (home.error) return <ErrorBox error={home.error} retry={home.reload} />;
  if (paths.error) return <ErrorBox error={paths.error} retry={paths.reload} />;
  if (practice.error) return <ErrorBox error={practice.error} retry={practice.reload} />;
  if (courses.error) return <ErrorBox error={courses.error} retry={courses.reload} />;

  const data = home.data;
  if (!data) return null;

  const first = user?.display_name.split(/\s+/)[0] ?? "";
  const pathList = paths.data?.paths ?? [];
  const lessonTotals = paths.data;
  const exerciseTotals = practice.data;
  const continuing = inProgressLessons(pathList);
  const studentCourses: CourseOut[] = (courses.data?.courses ?? []).filter(
    (course) => course.role_in_course === "student",
  );
  const dueCount = data.due_soon.length;
  const overallPercent = lessonTotals?.total_lessons
    ? Math.round((lessonTotals.completed_lessons / lessonTotals.total_lessons) * 100)
    : 0;

  return (
    <div className="stack" style={{ gap: 22 }}>
      <header className="page-head" style={{ marginBottom: 0 }}>
        <div>
          <h1>Welcome back{first ? `, ${first}` : ""}</h1>
          <p className="lead" style={{ marginBottom: 0 }}>
            Continue your journey and achieve your target.
          </p>
        </div>
        <Link className="btn" to="/classes">
          All classes
        </Link>
      </header>

      {data.courses.length === 0 && (
        <Empty title="You are not in a class yet">
          Join one with the code from your teacher on the <Link to="/classes">Classes</Link> page.
        </Empty>
      )}

      <div className="home-grid">
        <div className="home-main">
          <section className="home-hero">
            <HeroStars />
            <div className="hero-overline">Online course</div>
            <h2>Sharpen your skills with professional online courses</h2>
            <Link className="hero-cta" to="/learn">
              <span className="hero-dot" aria-hidden="true">
                ▶
              </span>
              {continuing.length > 0 ? "Continue learning" : "Join now"}
            </Link>
          </section>

          <div className="stat-row">
            <StatCard
              icon="◈"
              title="Lessons completed"
              caption={
                lessonTotals
                  ? `${lessonTotals.completed_lessons}/${lessonTotals.total_lessons}`
                  : "0/0"
              }
            />
            <StatCard
              icon="◎"
              title="Exercises completed"
              caption={
                exerciseTotals
                  ? `${exerciseTotals.completed_exercises}/${exerciseTotals.total_exercises}`
                  : "0/0"
              }
            />
            <StatCard icon="◷" title="Due soon" caption={String(dueCount)} />
          </div>

          <section className="stack" style={{ gap: 16 }}>
            <div className="section-head">
              <h2>{continuing.length > 0 ? "Continue learning" : "Start learning"}</h2>
              <Link className="see-all" to="/learn">
                See all
              </Link>
            </div>
            {continuing.length === 0 ? (
              <Empty title="Nothing in progress">
                Lessons you have started show up here.{" "}
                <Link to="/learn">Browse the library</Link> to begin.
              </Empty>
            ) : (
              <div className="course-row">
                {continuing.map((lesson) => (
                  <CourseProgressCard key={lesson.slug} lesson={lesson} />
                ))}
              </div>
            )}
          </section>

          <section className="card stack" style={{ gap: 12 }}>
            <div className="section-head">
              <h2>Due soon</h2>
              <Link className="see-all" to="/classes">
                See all
              </Link>
            </div>
            {data.due_soon.length === 0 ? (
              <span className="small dim">Nothing due. Nice.</span>
            ) : (
              <div>
                <div className="due-head">
                  <span>Assignment &amp; date</span>
                  <span className="due-type-head">Status</span>
                  <span className="due-course-head">Course</span>
                  <span className="due-head-actions">Actions</span>
                </div>
                <div className="due-table">
                  {data.due_soon.map((item) => (
                    <Link
                      key={item.assignment_id}
                      className="due-row"
                      to={`/classes/${item.course_id}/classwork/${item.assignment_id}`}
                    >
                      <span style={{ minWidth: 0 }}>
                        <span style={{ display: "block", fontWeight: 600, fontSize: 13 }}>
                          {item.title}
                        </span>
                        <span className="small dim">
                          {item.due_at ? formatDateTime(item.due_at) : "No due date"}
                        </span>
                      </span>
                      <span className="due-type">
                        {item.is_overdue ? (
                          <span className="tag tag-red">Overdue</span>
                        ) : (
                          <span className="tag tag-neutral">Open</span>
                        )}
                      </span>
                      <span className="due-course small muted">{item.course_code}</span>
                      <span className="due-row-actions">
                        <span className="tag tag-blue">Show details</span>
                      </span>
                    </Link>
                  ))}
                </div>
              </div>
            )}
          </section>

          <section className="card stack" style={{ gap: 8 }}>
            <div className="section-head">
              <h2>Latest from your classes</h2>
            </div>
            {data.posts.length === 0 ? (
              <span className="small dim">No announcements yet.</span>
            ) : (
              data.posts.map((post) => (
                <Link
                  key={post.id}
                  className="post-row"
                  to={`/classes/${post.course_id}/stream#post-${post.id}`}
                >
                  <span style={{ minWidth: 0 }}>
                    <span style={{ display: "block", fontWeight: 600 }}>
                      {!post.is_read && <span className="unread-dot" aria-label="unread" />}
                      {post.title || post.excerpt.split("\n")[0] || "Announcement"}
                    </span>
                    <span className="small dim">
                      {post.course_code} · {post.kind} · {relativeTime(post.published_at)}
                    </span>
                  </span>
                  <span className="tag tag-neutral">{post.kind}</span>
                </Link>
              ))
            )}
          </section>
        </div>

        <aside className="home-rail" aria-label="Your profile">
          <section className="card stack" style={{ gap: 18 }}>
            <div className="profile-block">
              <div
                className="profile-ring"
                style={{
                  background: `conic-gradient(var(--accent) 0 ${overallPercent}%, rgba(112, 45, 255, 0.15) ${overallPercent}% 100%)`,
                }}
                title={`${overallPercent}% of the curriculum complete`}
              >
                <span className="avatar" aria-hidden="true">
                  {initials(user?.display_name)}
                </span>
              </div>
              <div className="rail-title">
                {greeting()} {first}
              </div>
              <div className="small dim">
                {lessonTotals
                  ? `${lessonTotals.completed_lessons} of ${lessonTotals.total_lessons} lessons complete`
                  : "Continue your journey and achieve your target."}
              </div>
            </div>

            <div className="stack" style={{ gap: 8 }}>
              <div className="section-head">
                <h2 style={{ fontSize: 14 }}>Course progress</h2>
              </div>
              <PathProgressChart paths={pathList} />
            </div>

            <div className="stack" style={{ gap: 4 }}>
              <div className="section-head">
                <h2 style={{ fontSize: 14 }}>Your classes</h2>
              </div>
              {studentCourses.length === 0 ? (
                <span className="small dim">No classes yet.</span>
              ) : (
                <ClassList courses={studentCourses.slice(0, 5)} />
              )}
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}
