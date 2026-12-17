import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('safety center shows uninitialized, state/mode/audits and unavailable states', async ({ page, request }) => {
  await page.goto('/#safety');
  await expect(page.getByRole('heading', { name: '独立安全' })).toBeVisible();
  await expect(page.getByText('尚未初始化安全控制状态。')).toBeVisible();

  await command(request, 'safetyPopulated');
  await page.getByRole('button', { name: '重新读取安全状态' }).click();
  await expect(page.getByText('控制状态：已停止')).toBeVisible();
  await expect(page.getByText('运行模式：人工指导')).toBeVisible();
  await expect(page.getByText('STOP · 围栏 3')).toBeVisible();

  await command(request, 'broken');
  await page.getByRole('button', { name: '重新读取安全状态' }).click();
  await expect(page.getByRole('alert')).toContainText('安全控制状态不可用');
  await expect(page.getByText('控制状态：已停止')).toHaveCount(0);

  await command(request, 'reset');
  await page.getByRole('button', { name: '重新读取安全状态' }).click();
  await expect(page.getByText('尚未初始化安全控制状态。')).toBeVisible();
});

test('safety center refuses to show stale data when forbidden', async ({ page, request }) => {
  await command(request, 'safetyPopulated');
  await page.goto('/#safety');
  await expect(page.getByText('控制状态：已停止')).toBeVisible();
  await command(request, 'deny');
  await page.getByRole('button', { name: '重新读取安全状态' }).click();
  await expect(page.getByRole('alert')).toContainText('无权读取安全控制状态');
  await expect(page.getByText('控制状态：已停止')).toHaveCount(0);
});
