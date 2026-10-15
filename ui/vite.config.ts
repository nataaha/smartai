/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The FastAPI app (./bootstrap.sh) listens on :5000; override with VITE_API_PROXY.
const api = process.env.VITE_API_PROXY ?? "http://localhost:5000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Relative asset URLs, so the build works wherever it is mounted (FastAPI serves it at /ui/).
  base: "./",
  server: {
    proxy: { "/forms": api, "/connections": api, "/bi": api, "/auth": api, "/site": api },
    // The expression conformance cases and the sample form live with the server code.
    fs: { allow: [".."] },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
    css: false,
  },
});
