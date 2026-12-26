import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": path.resolve(__dirname, "./src") },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.VITE_PROXY_TARGET || "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    exclude: ["**/e2e/**", "**/node_modules/**", "**/dist/**"],
    // Each test file starts its own jsdom environment (~8s CPU). Running all
    // files at full CPU parallelism starves real-timer tests and causes false
    // findBy*/test-timeout failures; cap workers to keep the suite deterministic.
    maxWorkers: 4,
  },
});
