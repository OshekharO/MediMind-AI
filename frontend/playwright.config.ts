import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  reporter: "list",
  use: {
    baseURL: "http://127.0.0.1:5173",
    viewport: { width: 1280, height: 800 },
  },
  webServer: [
    {
      // Hermetic backend: blank every database credential so the test
      // server can never reach a real (production) database through the
      // operator's root .env. Empty process env vars take precedence
      // over .env files, and the app fails closed to honest fallbacks.
      command: "python -m uvicorn app.main:app --app-dir backend --port 8000",
      cwd: "..",
      env: {
        APP_ENV: "development",
        SUPABASE_URL: "",
        SUPABASE_ANON_KEY: "",
        SUPABASE_SERVICE_ROLE_KEY: "",
        DATABASE_URL: "",
        CORS_ORIGINS: "http://127.0.0.1:5173",
      },
      url: "http://127.0.0.1:8000/health",
      // Never reuse a server started outside this config: it may carry
      // real credentials or a deployed API URL, defeating hermeticity.
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      // Pin the API base to the test backend so a VITE_API_BASE_URL in
      // the operator's root .env can never redirect browser tests at a
      // deployed API.
      command: "npm run dev",
      env: {
        VITE_API_BASE_URL: "http://127.0.0.1:8000",
      },
      url: "http://127.0.0.1:5173",
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
});
