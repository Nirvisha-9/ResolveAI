import { defineConfig } from "@playwright/test";

const port = 8017;

export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  workers: 2,
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    channel: "chrome", // the installed Chrome, so nothing is downloaded
    screenshot: "only-on-failure",
  },
  webServer: {
    command: `uv run python tests/e2e_server.py ${port}`,
    cwd: "../backend",
    url: `http://127.0.0.1:${port}/`,
    timeout: 60_000,
  },
});
