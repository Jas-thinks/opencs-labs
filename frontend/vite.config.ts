import { createReadStream, statSync } from "node:fs";
import { resolve, sep } from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

const apiTarget = process.env.VITE_DEV_API_TARGET ?? "http://localhost:8000";
const datasetRoot = resolve(__dirname, process.env.OPENCE_DATASET_SERVING_DIR ?? "../datasets/serving");

/**
 * Dev-only: serve /dataset-files/<slug>/v<N>/<file> from the dataset serving tree,
 * matching what the nginx edge does in production (read-only, static).
 */
function serveDatasets(): Plugin {
  return {
    name: "opencs-serve-datasets",
    configureServer(server) {
      server.middlewares.use("/dataset-files", (req, res, next) => {
        const path = decodeURIComponent((req.url ?? "/").split("?")[0]);
        const file = resolve(datasetRoot, `.${path}`);
        if (!file.startsWith(datasetRoot + sep)) return next();
        try {
          const info = statSync(file);
          if (!info.isFile()) return next();
          res.setHeader("Content-Length", info.size);
          res.setHeader("Content-Type", file.endsWith(".json") ? "application/json" : "application/octet-stream");
          res.setHeader("Cache-Control", "public, max-age=3600");
          createReadStream(file).pipe(res);
        } catch {
          res.statusCode = 404;
          res.end("not found");
        }
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), serveDatasets()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
  worker: {
    format: "es",
  },
  build: {
    outDir: "dist",
    sourcemap: false,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
  },
});
