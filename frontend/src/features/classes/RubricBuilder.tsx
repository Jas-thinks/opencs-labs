import { useState } from "react";
import { api } from "../../api/client";
import type { AssignmentOut, RubricInput } from "../../api/types";

/**
 * Controlled rubric builder shared by "New assignment" (embedded in the form,
 * saved in the same request) and "Edit assignment" (saved separately).
 * Total marks = sum of criteria; typing a different total scales the criteria.
 */
export interface CriterionDraft {
  id?: string;
  key: string;
  label: string;
  description: string;
  max_points: string;
}

export interface RubricDraft {
  title: string;
  rows: CriterionDraft[];
}

export function slugKey(label: string, taken: Set<string>): string {
  const base =
    label.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 50) || "criterion";
  let key = base;
  let n = 2;
  while (taken.has(key)) key = `${base}-${n++}`;
  return key;
}

export function rubricTotal(rows: CriterionDraft[]): number {
  return Math.round(rows.reduce((sum, r) => sum + (Number(r.max_points) || 0), 0) * 100) / 100;
}

/** Scale criteria to a new total, rounding to 0.5 and fixing drift on the largest row. */
export function scaleRows(rows: CriterionDraft[], target: number): CriterionDraft[] {
  const current = rubricTotal(rows);
  if (!(target > 0) || rows.length === 0) return rows;
  if (current <= 0) {
    const each = Math.round((target / rows.length) * 2) / 2;
    return rows.map((r, i) => ({
      ...r,
      max_points: String(i === rows.length - 1 ? target - each * (rows.length - 1) : each),
    }));
  }
  const scaled = rows.map((r) => Math.round(((Number(r.max_points) || 0) * target * 2) / current) / 2);
  const drift = Math.round((target - scaled.reduce((a, b) => a + b, 0)) * 100) / 100;
  if (drift !== 0) {
    const largest = scaled.indexOf(Math.max(...scaled));
    scaled[largest] = Math.round((scaled[largest] + drift) * 100) / 100;
  }
  return rows.map((r, i) => ({ ...r, max_points: String(scaled[i]) }));
}

export function toRubricInput(draft: RubricDraft): RubricInput {
  return {
    title: draft.title.trim() || "Rubric",
    criteria: draft.rows.map((r, position) => ({
      id: r.id,
      key: r.key,
      label: r.label.trim(),
      description: r.description,
      max_points: Number(r.max_points) || 0,
      position,
    })),
  };
}

export const PRESETS: { id: string; label: string; build: (total: number) => RubricDraft }[] = [
  {
    id: "single",
    label: "Single overall score",
    build: (total) => ({
      title: "Overall",
      rows: [{ key: "overall", label: "Overall", description: "", max_points: String(total) }],
    }),
  },
  {
    id: "analysis",
    label: "Analysis / Code quality / Explanation",
    build: (total) => ({
      title: "Data analysis rubric",
      rows: scaleRows(
        [
          { key: "analysis", label: "Analysis and correctness", description: "Answers the questions with correct results", max_points: "50" },
          { key: "code", label: "Code quality", description: "Readable, idiomatic pandas; no repeated code", max_points: "30" },
          { key: "explanation", label: "Explanation", description: "Clear markdown narrative and interpretation", max_points: "20" },
        ],
        total,
      ),
    }),
  },
  {
    id: "project",
    label: "Project (data prep / EDA / visuals / conclusions)",
    build: (total) => ({
      title: "Project rubric",
      rows: scaleRows(
        [
          { key: "prep", label: "Data loading and cleaning", description: "", max_points: "25" },
          { key: "eda", label: "Exploration and aggregation", description: "", max_points: "30" },
          { key: "visuals", label: "Visualisation", description: "", max_points: "25" },
          { key: "conclusions", label: "Conclusions", description: "", max_points: "20" },
        ],
        total,
      ),
    }),
  },
];

export function RubricBuilder({
  value,
  onChange,
  structureLocked = false,
  courseAssignments,
  showPresets = true,
}: {
  value: RubricDraft;
  onChange: (next: RubricDraft) => void;
  structureLocked?: boolean;
  /** Offered for "Copy from a previous assignment". */
  courseAssignments?: AssignmentOut[];
  showPresets?: boolean;
}) {
  const { rows } = value;
  const total = rubricTotal(rows);
  const [totalText, setTotalText] = useState<string | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);
  const setRows = (next: CriterionDraft[]) => onChange({ ...value, rows: next });
  const update = (index: number, patch: Partial<CriterionDraft>) =>
    setRows(rows.map((r, i) => (i === index ? { ...r, ...patch } : r)));
  const move = (index: number, delta: number) => {
    const next = [...rows];
    const [row] = next.splice(index, 1);
    next.splice(index + delta, 0, row);
    setRows(next);
  };

  async function copyFrom(assignmentId: string) {
    setCopyError(null);
    try {
      const source = await api.rubric(assignmentId);
      onChange({
        title: source.title,
        rows: source.criteria.map((c) => ({
          key: c.key,
          label: c.label,
          description: c.description ?? "",
          max_points: String(c.max_points),
        })),
      });
    } catch {
      setCopyError("That assignment's rubric could not be loaded.");
    }
  }

  return (
    <div className="stack rubric-builder">
      {showPresets && !structureLocked && (
        <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
          <span className="small dim">Start from:</span>
          {PRESETS.map((preset) => (
            <button
              key={preset.id}
              className="btn btn-sm"
              type="button"
              onClick={() => onChange(preset.build(total > 0 ? total : 100))}
            >
              {preset.label}
            </button>
          ))}
          {courseAssignments && courseAssignments.length > 0 && (
            <select
              className="select"
              style={{ width: "auto" }}
              value=""
              aria-label="Copy rubric from a previous assignment"
              onChange={(e) => e.target.value && copyFrom(e.target.value)}
            >
              <option value="">Copy from a previous assignment…</option>
              {courseAssignments.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.title}
                </option>
              ))}
            </select>
          )}
        </div>
      )}
      {copyError && <div className="notice notice-error">{copyError}</div>}
      <input
        className="input"
        value={value.title}
        onChange={(e) => onChange({ ...value, title: e.target.value })}
        aria-label="Rubric title"
        placeholder="Rubric title"
      />
      {rows.map((row, index) => (
        <div key={row.id ?? `${row.key}-${index}`} className="rubric-row">
          <div className="stack-sm" style={{ flex: 1 }}>
            <input
              className="input"
              value={row.label}
              placeholder="Criterion"
              aria-label={`Criterion ${index + 1} name`}
              onChange={(e) => update(index, { label: e.target.value })}
            />
            <input
              className="input"
              value={row.description}
              placeholder="What earns full marks (shown to graders)"
              aria-label={`Criterion ${index + 1} description`}
              onChange={(e) => update(index, { description: e.target.value })}
            />
          </div>
          <input
            className="input"
            type="number"
            min={0}
            step="0.5"
            style={{ width: 90 }}
            value={row.max_points}
            onChange={(e) => update(index, { max_points: e.target.value })}
            aria-label={`Criterion ${index + 1} points`}
          />
          <div className="stack-sm">
            <button className="btn btn-ghost btn-sm" type="button" disabled={index === 0} onClick={() => move(index, -1)} aria-label="Move up">
              ↑
            </button>
            <button className="btn btn-ghost btn-sm" type="button" disabled={index === rows.length - 1} onClick={() => move(index, 1)} aria-label="Move down">
              ↓
            </button>
          </div>
          {!structureLocked && rows.length > 1 && (
            <button className="btn btn-ghost btn-sm" type="button" onClick={() => setRows(rows.filter((_, i) => i !== index))} aria-label="Remove criterion">
              ✕
            </button>
          )}
        </div>
      ))}
      <div className="spread" style={{ flexWrap: "wrap", gap: 8 }}>
        {!structureLocked ? (
          <button
            className="btn btn-ghost btn-sm"
            type="button"
            onClick={() =>
              setRows([
                ...rows,
                { key: slugKey("criterion", new Set(rows.map((r) => r.key))), label: "", description: "", max_points: "10" },
              ])
            }
          >
            + Add criterion
          </button>
        ) : (
          <span className="small dim">Students have submitted: criteria can be edited but not added or removed.</span>
        )}
        <label className="row small" style={{ gap: 8 }}>
          <span className="label" style={{ margin: 0 }}>Total marks</span>
          <input
            className="input"
            type="number"
            min={0.5}
            step="0.5"
            style={{ width: 100, fontWeight: 600 }}
            aria-label="Total marks"
            value={totalText ?? String(total)}
            onChange={(e) => setTotalText(e.target.value)}
            onBlur={() => {
              const target = Number(totalText);
              if (totalText !== null && target > 0 && target !== total) setRows(scaleRows(rows, target));
              setTotalText(null);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") (e.target as HTMLInputElement).blur();
            }}
          />
        </label>
      </div>
      <span className="small dim">
        Total marks is the sum of the criteria. Type a new total to scale every criterion proportionally.
      </span>
    </div>
  );
}
