#!/usr/bin/env node
/**
 * Run the lesson content checks inside Pyodide (the browser runtime) under Node.
 *
 * Same checks as scripts/verify_content.py (it is loaded into Pyodide and its
 * verify_lesson() is reused), so content must pass in BOTH CPython (notebook,
 * grader) and Pyodide (lesson pages). Needs Node >= 20 and the self-hosted
 * Pyodide from scripts/fetch_pyodide.py.
 *
 *   python scripts/verify_content.py --dump /tmp/lessons.json [--file ...]
 *   node scripts/verify_content_pyodide.mjs /tmp/lessons.json
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const repo = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const pyodideDir = resolve(repo, "frontend/public/pyodide");
const lessonsPath = process.argv[2];
if (!lessonsPath) {
  console.error("usage: node scripts/verify_content_pyodide.mjs <lessons.json>");
  process.exit(2);
}

const { loadPyodide } = await import(pathToFileURL(resolve(pyodideDir, "pyodide.mjs")).href);
const show = (line) => /^(ERROR|WARN|    )/.test(line) && console.log(line);
const py = await loadPyodide({ indexURL: pyodideDir + "/", stdout: show, stderr: () => {} });
await py.loadPackage(["numpy", "pandas", "matplotlib", "scipy", "statsmodels", "scikit-learn", "patsy", "tzdata"], {
  messageCallback: () => {},
});

// Datasets at the same path content uses; the verifier reads them in place.
py.FS.mkdirTree("/opt/opencs/datasets");
py.FS.mount(py.FS.filesystems.NODEFS, { root: resolve(repo, "datasets/serving") }, "/opt/opencs/datasets");
py.FS.mkdirTree("/verify");
py.FS.writeFile("/verify/verify_content.py", readFileSync(resolve(repo, "scripts/verify_content.py")));
py.FS.writeFile("/verify/lessons.json", readFileSync(lessonsPath));

const started = Date.now();
const summary = py.runPython(`
import json, os, sys, time
os.environ["MPLBACKEND"] = "Agg"
sys.path.insert(0, "/verify")
import verify_content as v
v.SERVING = v.MOUNT          # files are mounted at the authored path already
report = v.Report()
lessons = json.load(open("/verify/lessons.json"))
for lesson in lessons:
    t = time.time()
    v.verify_lesson(lesson, report, False)
    took = time.time() - t
    if took > 20:
        report.warn(f"{lesson['slug']}: slow in Pyodide ({took:.0f}s for the whole lesson)")
c = report.counts
json.dumps({"lessons": len(lessons), "cells": c["cells"], "exercises": c["exercises"], "debug": c["debug"],
            "errors": len(report.errors), "warnings": len(report.warnings)})
`);
const result = JSON.parse(summary);
console.log(
  `\npyodide ${py.version}: verified ${result.cells} cells, ${result.exercises} exercise blocks, ` +
    `${result.debug} debug blocks in ${result.lessons} lessons (${Math.round((Date.now() - started) / 1000)}s): ` +
    `${result.errors} errors, ${result.warnings} warnings`,
);
process.exit(result.errors ? 1 : 0);
