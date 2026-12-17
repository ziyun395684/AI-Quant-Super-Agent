import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('data center shows empty, frozen snapshots and unavailable states', async ({ page, request }) => {
  await page.goto('/#data');
  await expect(page.getByRole('heading', { name: '数据中心' })).toBeVisible();
  await expect(page.getByText('暂无冻结的 PIT 数据快照。')).toBeVisible();

  await command(request, 'dataPopulated');
  await page.getByRole('button', { name: '重新读取数据快照' }).click();
  await expect(page.getByText('数据集版本 v1')).toBeVisible();
  await expect(page.getByText('3 个数据点')).toBeVisible();

  await command(request, 'broken');
  await page.getByRole('button', { name: '重新读取数据快照' }).click();
  await expect(page.getByRole('alert')).toContainText('数据快照不可用');
  await expect(page.getByText('3 个数据点')).toHaveCount(0);

  await command(request, 'reset');
  await page.getByRole('button', { name: '重新读取数据快照' }).click();
  await expect(page.getByText('暂无冻结的 PIT 数据快照。')).toBeVisible();
});

test('data center refuses to show stale data when forbidden', async ({ page, request }) => {
  await command(request, 'dataPopulated');
  await page.goto('/#data');
  await expect(page.getByText('3 个数据点')).toBeVisible();
  await command(request, 'deny');
  await page.getByRole('button', { name: '重新读取数据快照' }).click();
  await expect(page.getByRole('alert')).toContainText('无权读取数据快照');
  await expect(page.getByText('3 个数据点')).toHaveCount(0);
});
