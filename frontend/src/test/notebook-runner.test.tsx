import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

// CodeMirror needs layout APIs jsdom lacks; the runner's saved-output rendering
// does not depend on the editor, so replace it with a plain textarea.
vi.mock("../components/code/CodeEditor", () => ({
  CodeEditor: ({ value }: { value: string }) => <textarea readOnly value={value} />,
}));

import { NotebookRunner } from "../components/code/NotebookRunner";
import type { NotebookDocument } from "../api/types";

const DOCUMENT: NotebookDocument = {
  cells: [
    { cell_type: "markdown", source: "# Iris via the host serving path" },
    {
      cell_type: "code",
      execution_count: 7,
      source:
        'import pandas as pd\niris = pd.read_csv("/home/student/opencs/datasets/serving/iris/v1/iris.csv")\niris.shape',
      outputs: [
        {
          output_type: "execute_result",
          execution_count: 7,
          data: { "text/plain": "(150, 5)" },
        },
      ],
    },
    {
      cell_type: "code",
      execution_count: 8,
      source: "iris.head()",
      outputs: [
        {
          output_type: "execute_result",
          execution_count: 8,
          data: { "text/plain": "   sepal_length  sepal_width\n0           5.1          3.5" },
        },
      ],
    },
  ],
};

describe("NotebookRunner saved-output hydration", () => {
  it("renders submitted outputs and execution counts before any run", () => {
    render(<NotebookRunner document={DOCUMENT} namespace="grading:test" />);
    expect(screen.getByText(/Showing the submitted notebook/)).toBeInTheDocument();
    expect(screen.getByText(/2\/2 code cells executed/)).toBeInTheDocument();
    expect(screen.getByText(/2 with saved outputs/)).toBeInTheDocument();
    expect(screen.getAllByText("(150, 5)").length).toBeGreaterThan(0);
    expect(screen.getAllByText(/In \[7\]/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Submitted output/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/0\/2 code cells ran in this browser/)).toBeNull();
  });
});
