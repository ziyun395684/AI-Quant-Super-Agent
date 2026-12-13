import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './test',
  workers: 1,
  fullyParallel: false,
  outputDir: '../artifacts/m12-readonly-console/playwright',
  reporter: [['list'], ['junit', { outputFile: '../artifacts/m12-readonly-console/e2e.xml' }]],
  use: {
    browserName: 'chromium', channel: 'msedge',
    baseURL: 'http://127.0.0.1:15684',
    screenshot: 'only-on-failure', trace: 'retain-on-failure',
  },
  webServer: {
    command: 'node test/fixture-server.mjs', url: 'http://127.0.0.1:15684',
    reuseExistingServer: false,
  },
});
