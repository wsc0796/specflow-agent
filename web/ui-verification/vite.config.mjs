import { defineConfig } from "vite";
import { fileURLToPath } from "node:url";
import os from "node:os";
import path from "node:path";
import { offlineMock } from "./offline-mock.mjs";
export default defineConfig({
  root: fileURLToPath(new URL("../", import.meta.url)),
  base: "/app/",
  cacheDir: path.join(os.tmpdir(), "specflow-ios-vite-cache"),
  plugins: [offlineMock()],
  build: {
    outDir:
      process.env.SPECFLOW_UI_BUILD ??
      path.join(os.tmpdir(), "specflow-ios-build"),
  },
  preview: { host: "127.0.0.1", port: 5377, strictPort: true },
});
