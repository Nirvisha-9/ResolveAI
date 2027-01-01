import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const api = "http://127.0.0.1:8000";
const routes = ["auth", "me", "alerts", "metrics", "incidents", "actions", "detection-runs"];

export default defineConfig({
  plugins: [react()],
  // Only for "npm run dev". The built files are served by the API itself.
  server: { proxy: Object.fromEntries(routes.map((r) => [`/${r}`, api])) },
  test: { environment: "jsdom", include: ["tests/**/*.test.tsx"] },
});
