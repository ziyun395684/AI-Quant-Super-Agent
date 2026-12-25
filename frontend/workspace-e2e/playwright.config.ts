import { defineConfig } from '@playwright/test';
import { resolve } from 'node:path';

const port = Number(process.env.AQS_WORKSPACE_PORT);
const run = process.env.AQS_BROWSER_RUN;
if (!run || !Number.isInteger(port) || port < 1024 || port > 65535) {
  throw new Error('Supply a fresh AQS_BROWSER_RUN and loopback AQS_WORKSPACE_PORT.');
}

export default defineConfig({
  testDir: '.', testMatch: process.env.AQS_BROWSER_T35 === '1' ? 't35.spec.ts'
    : process.env.AQS_BROWSER_VERIFY === '1' ? 'verify.spec.ts'
    : process.env.AQS_BROWSER_UNIFIED === '1' ? 'unified.spec.ts'
    : process.env.AQS_BROWSER_ACCESS === '1' ? 'access.spec.ts' : 'accounts.spec.ts',
  ...(process.env.AQS_BROWSER_T35 === 'regression'
    ? { grep: /独立界面在切换账户|本机合成研究归档|合成用量持久累加/ } : {}),
  workers: 1, retries: 0, timeout: 240000,
  outputDir: resolve(run, 'playwright'),
  reporter: [['list'], ['junit', { outputFile: resolve(run, 'browser.xml') }]],
  use: {
    browserName: 'chromium', channel: 'msedge', baseURL: 'http://127.0.0.1:' + port,
    actionTimeout: 12000, serviceWorkers: 'block', trace: 'off', screenshot: 'off', video: 'off',
    launchOptions: { args: ['--disable-background-networking', '--disable-component-update',
      '--no-first-run', '--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'] },
  },
});
