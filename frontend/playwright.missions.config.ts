import { defineConfig } from '@playwright/test';
import { resolve } from 'node:path';
import legacy from './playwright.config';

// The browser writes into a new test run. Never reuse a server or an operator workspace.
const home = process.env.AQS_BROWSER_RUN;
const dist = process.env.AQS_BUILD_HOME;
if (!home || !dist) throw new Error('Supply new AQS_BROWSER_RUN and isolated AQS_BUILD_HOME');
const regression = process.env.AQS_REGRESSION === '1';
export default defineConfig({
  ...legacy,
  testDir: regression ? './test' : './mission-e2e',
  outputDir: resolve(home, 'playwright'),
  reporter: [['list'], ['junit', { outputFile: resolve(home, 'browser.xml') }]],
  use: {
    ...legacy.use, serviceWorkers: 'block',
    launchOptions: { args: ['--disable-background-networking', '--disable-component-update',
      '--no-first-run', '--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'] },
  },
  webServer: regression ? {
    cwd: dist, command: 'node "' + resolve('test/fixture-server.mjs') + '"',
    url: 'http://127.0.0.1:15684', reuseExistingServer: false,
  } : undefined,
});
