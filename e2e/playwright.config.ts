// Browser tests — sweng template (~/sweng/templates/e2e). Every page is checked at phone and
// desktop width, light and dark, in Chromium and WebKit (Safari's engine).
// The project supplies ./start-server.sh: starts the app on $E2E_PORT against a THROWAWAY database.
import { defineConfig } from "@playwright/test";

const PORT = Number(process.env.E2E_PORT ?? 5055);
const sizes = { phone: { width: 390, height: 844 }, desktop: { width: 1280, height: 800 } };
// WebKit (Safari engine) needs Ubuntu libraries; on Arch run it via Docker: E2E_WEBKIT=1 (see README).
const engines = (process.env.E2E_WEBKIT === "1" ? ["chromium", "webkit"] : ["chromium"]) as ("chromium" | "webkit")[];
const schemes = ["light", "dark"] as const;

const projects: any[] = [{ name: "setup", testMatch: /.*\.setup\.ts/, use: { browserName: "chromium" } }];
for (const browserName of engines)
  for (const [size, viewport] of Object.entries(sizes))
    for (const colorScheme of schemes)
      projects.push({
        name: `${browserName}-${size}-${colorScheme}`,
        testMatch: /.*\.spec\.ts/,
        dependencies: ["setup"],
        use: { browserName, viewport, colorScheme, hasTouch: size === "phone" },
      });

export default defineConfig({
  testDir: ".",
  fullyParallel: false,
  workers: 1,                     // one shared throwaway DB
  retries: 0,
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  expect: { toHaveScreenshot: { maxDiffPixelRatio: 0.01, animations: "disabled" } },
  snapshotPathTemplate: "baselines/{projectName}/{arg}{ext}",
  use: { baseURL: `http://127.0.0.1:${PORT}`, trace: "retain-on-failure" },
  webServer: {
    command: `E2E_PORT=${PORT} ./start-server.sh`,
    url: `http://127.0.0.1:${PORT}/login`,
    reuseExistingServer: process.env.E2E_EXTERNAL_SERVER === "1",   // Docker runs reuse the host's server
    timeout: 60_000,
    gracefulShutdown: { signal: "SIGTERM", timeout: 10_000 },   // lets start-server.sh stop its Postgres
  },
  projects,
});
