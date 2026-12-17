import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('replay center shows empty, replay fills and unavailable states', async ({ page, request }) => {
  await page.goto('/#replay');
  await expect(page.getByRole('heading', { name: '历史回放' })).toBeVisible();
  await expect(page.getByText('暂无历史回放记录。')).toBeVisible();

  await command(request, 'replayPopulated');
  await page.getByRole('button', { name: '重新读取回放记录' }).click();
  await expect(page.getByText('SYNTH-ACC-1')).toBeVisible();
  await expect(page.getByText('买入 SYN_A × 2 @ 10 · 费用 0.02')).toBeVisible();

  await command(request, 'broken');
  await page.getByRole('button', { name: '重新读取回放记录' }).click();
  await expect(page.getByRole('alert')).toContainText('历史回放记录不可用');
  await expect(page.getByText('SYNTH-ACC-1')).toHaveCount(0);

  await command(request, 'reset');
  await page.getByRole('button', { name: '重新读取回放记录' }).click();
  await expect(page.getByText('暂无历史回放记录。')).toBeVisible();
});

test('replay center refuses to show stale data when forbidden', async ({ page, request }) => {
  await command(request, 'replayPopulated');
  await page.goto('/#replay');
  await expect(page.getByText('SYNTH-ACC-1')).toBeVisible();
  await command(request, 'deny');
  await page.getByRole('button', { name: '重新读取回放记录' }).click();
  await expect(page.getByRole('alert')).toContainText('无权读取历史回放记录');
  await expect(page.getByText('SYNTH-ACC-1')).toHaveCount(0);
});
