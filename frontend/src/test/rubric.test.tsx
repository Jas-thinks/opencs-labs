import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { neutraliseMagics } from "../components/code/NotebookRunner";
import {
  PRESETS,
  RubricBuilder,
  rubricTotal,
  scaleRows,
  toRubricInput,
  type RubricDraft,
} from "../features/classes/RubricBuilder";

const rows = (...points: number[]) =>
  points.map((p, i) => ({ key: `k${i}`, label: `L${i}`, description: "", max_points: String(p) }));

describe("rubric helpers", () => {
  it("scales criteria to a new total exactly", () => {
    const scaled = scaleRows(rows(50, 30, 20), 40);
    expect(scaled.map((r) => r.max_points)).toEqual(["20", "12", "8"]);
    expect(rubricTotal(scaleRows(rows(1, 1, 1), 10))).toBe(10);
    expect(rubricTotal(scaleRows(rows(0, 0), 7))).toBe(7);
  });
  it("presets honour the requested total", () => {
    for (const preset of PRESETS) expect(rubricTotal(preset.build(60).rows)).toBe(60);
  });
  it("serialises positions in order", () => {
    const input = toRubricInput({ title: " ", rows: rows(5, 5) });
    expect(input.title).toBe("Rubric");
    expect(input.criteria.map((c) => [c.key, c.position, c.max_points])).toEqual([
      ["k0", 0, 5],
      ["k1", 1, 5],
    ]);
  });
});

function Harness() {
  const [value, setValue] = useState<RubricDraft>(PRESETS[0].build(100));
  return (
    <>
      <RubricBuilder value={value} onChange={setValue} />
      <output data-testid="total">{rubricTotal(value.rows)}</output>
      <output data-testid="count">{value.rows.length}</output>
    </>
  );
}

describe("RubricBuilder", () => {
  it("adds criteria, applies presets and scales from the total field", () => {
    render(<Harness />);
    fireEvent.click(screen.getByText("+ Add criterion"));
    expect(screen.getByTestId("count").textContent).toBe("2");
    expect(screen.getByTestId("total").textContent).toBe("110");
    fireEvent.click(screen.getByText("Analysis / Code quality / Explanation"));
    expect(screen.getByTestId("count").textContent).toBe("3");
    const total = screen.getByLabelText("Total marks");
    fireEvent.change(total, { target: { value: "25" } });
    fireEvent.blur(total);
    expect(screen.getByTestId("total").textContent).toBe("25");
  });
});

describe("neutraliseMagics", () => {
  it("replaces line magics and shell escapes, skips cell magics", () => {
    expect(neutraliseMagics("%matplotlib inline\nx = 1\n  !pip install a")).toBe("pass\nx = 1\n  pass");
    expect(neutraliseMagics("%%time\nx=1")).toMatch(/^pass/);
  });
});
