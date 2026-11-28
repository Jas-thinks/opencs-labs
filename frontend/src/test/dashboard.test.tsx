import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { LearnerDashboard } from "../api/types";
import { ActivityCalendar, LearnerKpis } from "../features/grading/LearnerCharts";

const today = new Date().toISOString().slice(0, 10);
const data: LearnerDashboard = {
  kpis: {
    lessons_completed: 3, lessons_total: 40, problems_solved: 2, problems_attempted: 4, acceptance_rate: 0.5,
    current_streak: 2, longest_streak: 5, average_score: 81.5, active_days_30: 6, minutes_this_week: 42,
  },
  activity: [{ date: today, count: 7, runs: 4, checks_passed: 2, practice: 1, completed: 0, items: ["Series, DataFrame and Index"] }],
  time_per_week: [], modules: [], practice: [], score_trend: [], next_lesson: null, weakest_topics: [],
};

describe("learner dashboard", () => {
  it("shows KPIs", () => {
    render(<MemoryRouter><LearnerKpis data={data} /></MemoryRouter>);
    expect(screen.getByText("2 days")).toBeInTheDocument();
    expect(screen.getByText("50% of submissions accepted")).toBeInTheDocument();
    expect(screen.getByText("81.5%")).toBeInTheDocument();
  });
  it("drills into a calendar day", () => {
    render(<MemoryRouter><ActivityCalendar data={data} /></MemoryRouter>);
    fireEvent.click(screen.getByLabelText(`${today}: 7 interactions`));
    expect(screen.getByText(/4 cells run/)).toBeInTheDocument();
    expect(screen.getByText("Series, DataFrame and Index")).toBeInTheDocument();
  });
});
