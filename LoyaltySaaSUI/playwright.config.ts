import { defineConfig, devices } from '@playwright/test'

const baseURL = process.env.PLAYWRIGHT_BASE_URL ?? 'http://127.0.0.1:4173'

export default defineConfig({
  testDir: './tests/e2e',
  testMatch: process.env.PLAYWRIGHT_AUTH_REAL === '1' ? '**/*-real.spec.ts' : '**/*.spec.ts',
  testIgnore: process.env.PLAYWRIGHT_AUTH_REAL === '1' ? [] : '**/*-real.spec.ts',
  fullyParallel: true,
  workers: 2,
  reporter: 'list',
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
    { name: 'firefox', use: { ...devices['Desktop Firefox'] } },
    { name: 'webkit', use: { ...devices['Desktop Safari'] } },
  ],
  use: {
    baseURL,
    ignoreHTTPSErrors: baseURL === 'https://127.0.0.1.nip.io:16443',
    trace: 'retain-on-failure',
  },
})
