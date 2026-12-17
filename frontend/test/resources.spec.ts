import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('resources center shows empty, budget accounts, circuits and unavailable states', async ({ page, request }) => {
  await page.goto('/#resources');
  await expect(page.getByRole('heading', { name: '资源与预算' })).toBeVisible();
  await expect(page.getByText('暂无预算账户。')).toBeVisible();

  await command(request, 'resourcesPopulated');
  await page.getByRole('button', { name: '重新读取预算' }).click();
  await expect(page.getByText('任务 · TASK-1')).toBeVisible();
  await expect(page.getByText('限额：5.00 元 · 已用：1.20 元 · 预留：0.30 元')).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('项目 PROJ-1');

  await command(request, 'broken');
  await page.getByRole('button', { name: '重新读取预算' }).click();
  await expect(page.getByRole('alert')).toContainText('资源与预算不可用');
  await expect(page.getByText('任务 · TASK-1')).toHaveCount(0);

  await command(request, 'reset');
  await page.getByRole('button', { name: '重新读取预算' }).click();
  await expect(page.getByText('暂无预算账户。')).toBeVisible();
});

test('resources center refuses to show stale data when forbidden', async ({ page, request }) => {
  await command(request, 'resourcesPopulated');
  await page.goto('/#resources');
  await expect(page.getByText('任务 · TASK-1')).toBeVisible();
  await command(request, 'deny');
  await page.getByRole('button', { name: '重新读取预算' }).click();
  await expect(page.getByRole('alert')).toContainText('无权读取资源与预算');
  await expect(page.getByText('任务 · TASK-1')).toHaveCount(0);
});
