import { describe, expect, it, vi } from "vitest";
import {
  DATASET_MOUNT,
  DATASET_SERVING_MOUNT,
  datasetRootFor,
  referencedDatasetFiles,
  type WorkerRequest,
  type WorkerResponse,
} from "../runtime/protocol";
import { PythonRuntime } from "../runtime/runtime";

class FakeWorker {
  onmessage: ((event: MessageEvent<WorkerResponse>) => void) | null = null;
  onerror: ((event: ErrorEvent) => void) | null = null;
  sent: WorkerRequest[] = [];
  terminated = false;
  constructor(private behaviour: (req: WorkerRequest, reply: (r: WorkerResponse) => void) => void) {}
  postMessage(req: WorkerRequest) {
    this.sent.push(req);
    queueMicrotask(() => this.behaviour(req, (r) => this.onmessage?.({ data: r } as MessageEvent<WorkerResponse>)));
  }
  terminate() {
    this.terminated = true;
  }
}

function echoWorker() {
  return new FakeWorker((req, reply) => {
    if (req.type === "init") reply({ type: "ready", version: "x", python: "3.14.2" });
    if (req.type === "run") {
      reply({ type: "executing", id: req.id });
      reply({
        type: "result",
        id: req.id,
        ok: true,
        outputs: [{ output_type: "stream", name: "stdout", text: req.code }],
        durationMs: 1,
      });
    }
  });
}

describe("referencedDatasetFiles", () => {
  it("finds mount paths in code", () => {
    const code = `pd.read_csv("/opt/opencs/datasets/tips/v1/tips.csv")\nopen('/opt/opencs/datasets/pydata-book/v1/examples/ex1.csv')`;
    expect(referencedDatasetFiles(code)).toEqual(["tips/v1/tips.csv", "pydata-book/v1/examples/ex1.csv"]);
  });
  it("rejects traversal", () => {
    expect(referencedDatasetFiles("/opt/opencs/datasets/a/v1/../../etc")).toEqual([]);
  });
  it("recognises the cluster serving path and picks its mount root", () => {
    const code = `pd.read_csv("/home/student/opencs/datasets/serving/iris/v1/iris.csv")`;
    expect(referencedDatasetFiles(code)).toEqual(["iris/v1/iris.csv"]);
    expect(datasetRootFor(code)).toBe(DATASET_SERVING_MOUNT);
    expect(datasetRootFor("/opt/opencs/datasets/tips/v1/tips.csv")).toBe(DATASET_MOUNT);
  });
});

describe("PythonRuntime", () => {
  it("boots lazily and runs code with mounted files", async () => {
    const worker = echoWorker();
    const runtime = new PythonRuntime(() => worker as never);
    expect(runtime.getSnapshot().status).toBe("idle");
    const result = await runtime.run("print(1) # /opt/opencs/datasets/iris/v1/iris.csv", { namespace: "n" });
    expect(result.ok).toBe(true);
    const run = worker.sent.find((m) => m.type === "run");
    expect(run).toMatchObject({ namespace: "n", files: ["iris/v1/iris.csv"] });
    expect(runtime.getSnapshot()).toMatchObject({ status: "ready", python: "3.14.2" });
  });

  it("terminates the worker when the time limit is exceeded", async () => {
    vi.useFakeTimers();
    const workers: FakeWorker[] = [];
    const runtime = new PythonRuntime(() => {
      const w = new FakeWorker((req, reply) => {
        if (req.type === "init") reply({ type: "ready", version: "x", python: "3" });
        if (req.type === "run") reply({ type: "executing", id: req.id }); // never finishes
      });
      workers.push(w);
      return w as never;
    });
    const pending = runtime.run("while True: pass", { namespace: "n", timeoutMs: 500 });
    await vi.advanceTimersByTimeAsync(600);
    const result = await pending;
    expect(result).toMatchObject({ ok: false, interrupted: "timeout" });
    expect(result.error?.ename).toBe("TimeoutError");
    expect(workers[0].terminated).toBe(true);
    expect(runtime.getSnapshot().status).toBe("idle");
    const generation = runtime.generation;
    void runtime.run("1", { namespace: "n" });
    await vi.advanceTimersByTimeAsync(1);
    expect(runtime.generation).toBe(generation + 1);
    vi.useRealTimers();
  });

  it("merges document files and forwards the serving mount root", async () => {
    const worker = echoWorker();
    const runtime = new PythonRuntime(() => worker as never);
    await runtime.run("x = 1", {
      namespace: "grading",
      files: ["iris/v1/iris.csv"],
      datasetRoot: DATASET_SERVING_MOUNT,
    });
    const run = worker.sent.find((m) => m.type === "run");
    expect(run).toMatchObject({
      files: ["iris/v1/iris.csv"],
      datasetRoot: DATASET_SERVING_MOUNT,
    });
  });

  it("sends tests for checks in a separate namespace", async () => {
    const worker = echoWorker();
    const runtime = new PythonRuntime(() => worker as never);
    await runtime.check("x = 1", [{ id: "t", code: "assert x == 1" }], { namespace: "lesson" });
    const run = worker.sent.find((m) => m.type === "run");
    expect(run).toMatchObject({ namespace: "lesson::check", tests: [{ id: "t" }] });
  });
});

describe("indirect dataset paths", () => {
  it("treats directory prefixes and templates as whole-dataset references", async () => {
    const { referencedDatasetDirs } = await import("../runtime/protocol");
    const code = `base = "/opt/opencs/datasets/movielens-1m/v1/"\nf"/opt/opencs/datasets/us-baby-names/v1/yob/yob{year}.txt"\npd.read_csv("/opt/opencs/datasets/tips/v1/tips.csv")`;
    expect(referencedDatasetDirs(code)).toEqual(["movielens-1m/v1", "us-baby-names/v1"]);
    expect(referencedDatasetFiles(code)).toEqual(["tips/v1/tips.csv"]);
  });
});
