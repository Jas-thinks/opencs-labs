import { Link } from "react-router-dom";
import type { CourseOut, PathSummary } from "../../api/types";
import { Progress } from "../../components/ui";
import { initials } from "../../lib/name";

/** One KPI tile. `caption` is the headline value, `title` the label beneath. */
export function StatCard({
  icon,
  caption,
  title,
}: {
  icon: string;
  caption: string;
  title: string;
}) {
  return (
    <div className="card stat-card">
      <span className="stat-icon" aria-hidden="true">
        {icon}
      </span>
      <div style={{ minWidth: 0 }}>
        <div className="stat-title">{title}</div>
        <div className="stat-caption">{caption}</div>
      </div>
    </div>
  );
}

/** A lesson the student has started but not finished. */
export interface InProgressLesson {
  slug: string;
  title: string;
  moduleTitle: string;
  pathTitle: string;
  /** Completion of the whole path this lesson belongs to. */
  pathPercent: number;
  estimatedMinutes: number;
}

/**
 * Flatten the curriculum into the lessons currently in progress.
 *
 * Ordering is curriculum order (path → module → lesson) because the API does
 * not expose a last-touched timestamp; the heading reflects that rather than
 * claiming recency.
 */
export function inProgressLessons(paths: PathSummary[], limit = 3): InProgressLesson[] {
  const found: InProgressLesson[] = [];
  for (const path of paths) {
    for (const module of path.modules) {
      for (const lesson of module.lessons) {
        if (lesson.status !== "in_progress") continue;
        found.push({
          slug: lesson.slug,
          title: lesson.title,
          moduleTitle: module.title,
          pathTitle: path.title,
          pathPercent: path.progress_percent,
          estimatedMinutes: lesson.estimated_minutes,
        });
        if (found.length >= limit) return found;
      }
    }
  }
  return found;
}

export function CourseProgressCard({ lesson }: { lesson: InProgressLesson }) {
  return (
    <Link className="card card-link course-card" to={`/learn/${lesson.slug}`}>
      <div className="course-thumb" aria-hidden="true">
        {lesson.moduleTitle.slice(0, 2).toUpperCase()}
      </div>
      <span className="tag">{lesson.moduleTitle}</span>
      <div className="course-title">{lesson.title}</div>
      <Progress percent={lesson.pathPercent} />
      <div className="course-meta">
        <span>{lesson.pathPercent}% complete</span>
        <span>{lesson.estimatedMinutes} min</span>
      </div>
      <div className="small dim">{lesson.pathTitle}</div>
    </Link>
  );
}

/** A deterministic decorative star field for the hero banner (Figma motif). */
export function HeroStars() {
  const stars = [
    { top: "10%", left: "72%", size: 26, opacity: 0.5 },
    { top: "44%", left: "86%", size: 16, opacity: 0.35 },
    { top: "18%", left: "92%", size: 34, opacity: 0.28 },
    { top: "66%", left: "78%", size: 20, opacity: 0.45 },
    { top: "70%", left: "94%", size: 12, opacity: 0.4 },
  ];
  return (
    <span className="hero-stars" aria-hidden="true">
      {stars.map((star, index) => (
        <svg
          key={index}
          width={star.size}
          height={star.size}
          viewBox="0 0 24 24"
          style={{ top: star.top, left: star.left, opacity: star.opacity }}
          fill="currentColor"
        >
          <path d="M12 0c.6 6.3 5.7 11.4 12 12-6.3.6-11.4 5.7-12 12-.6-6.3-5.7-11.4-12-12C6.3 11.4 11.4 6.3 12 0Z" />
        </svg>
      ))}
    </span>
  );
}

/**
 * Per-path completion as a small bar chart.
 *
 * Built from real `progress_percent` values rather than the design's
 * decorative stacked blocks, so the panel carries meaning.
 */
export function PathProgressChart({ paths }: { paths: PathSummary[] }) {
  const shown = paths.slice(0, 5);
  const segments = 5;
  return (
    <div className="rail-chart">
      {shown.map((path) => {
        const filled = Math.min(
          segments,
          Math.round((path.progress_percent / 100) * segments),
        );
        return (
          <div
            className="rail-bar"
            key={path.slug}
            title={`${path.title}: ${path.progress_percent}%`}
          >
            <div className="rail-stack">
              {/* Fill from the bottom: the last segments light up first. */}
              {Array.from({ length: segments }, (_, index) => (
                <span
                  key={index}
                  className={`rail-seg${index >= segments - filled ? " filled" : ""}`}
                />
              ))}
            </div>
            <span className="rail-bar-label">{path.progress_percent}%</span>
          </div>
        );
      })}
      {shown.length === 0 && <span className="small dim">No paths yet.</span>}
    </div>
  );
}

/** "Your classes" rail list — the real replacement for the mockup's mentor list. */
export function ClassList({ courses }: { courses: CourseOut[] }) {
  return (
    <div>
      {courses.map((course) => (
        <Link className="rail-item" key={course.id} to={`/classes/${course.id}/stream`}>
          <span className="avatar avatar-sm" aria-hidden="true">
            {initials(course.name)}
          </span>
          <span style={{ minWidth: 0 }}>
            <span className="rail-item-name" style={{ display: "block" }}>
              {course.name}
            </span>
            <span className="rail-item-sub">
              {course.code} · {course.term}
            </span>
          </span>
        </Link>
      ))}
    </div>
  );
}
