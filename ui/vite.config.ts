import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// npm run build writes the pages into the Python package, which serves them at /.
// npm run dev serves them at http://127.0.0.1:5173 and sends /api to scicumulus ui on port 8000.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../src/scicumulus/web/static",
    emptyOutDir: true,
    chunkSizeWarningLimit: 1500,
  },
  server: {
    host: "127.0.0.1",
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test-setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
