import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { Chart, binValues, quartiles } from "../components/Chart";

describe("lesson charts", () => {
  it("bins values into equal-width buckets", () => {
    const bins = binValues([1, 2, 2, 3, 9, 10], 3);
    expect(bins.map((b) => b.count)).toEqual([4, 0, 2]);
    expect(bins[0].lo).toBe(1);
    expect(bins[2].hi).toBeCloseTo(10);
  });

  it("computes quartiles with linear interpolation", () => {
    expect(quartiles([1, 2, 3, 4, 5])).toEqual([1, 2, 3, 4, 5]);
    expect(quartiles([1, 2, 3, 4])[2]).toBeCloseTo(2.5);
  });

  it("renders histogram and box charts that used to draw nothing", () => {
    const hist = render(<Chart title="h" spec={{ type: "histogram", x: "a", bins: 4, data: [{ a: 1 }, { a: 2 }, { a: 5 }] }} />);
    expect(hist.container.querySelectorAll("rect").length).toBe(4);
    const box = render(
      <Chart title="b" spec={{ type: "box", x: "g", y: "v", data: [{ g: "No", v: 1 }, { g: "No", v: 3 }, { g: "Yes", v: 2 }] }} />,
    );
    expect(box.container.textContent).toContain("Yes");
    expect(box.container.querySelectorAll("rect").length).toBe(2);
  });
});
