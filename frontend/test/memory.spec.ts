import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('memory center shows empty, verified memories and unavailable states', async ({ page, request }) => {
  await page.goto('/#memory');
  await expect(page.getByRole('heading', { name: '记忆与进化' })).toBeVisible();
  await expect(page.getByText('暂无已验证的共享记忆。')).toBeVisible();

  await command(request, 'memoryPopulated');
  await page.getByRole('button', { name: '重新读取记忆' }).click();
  await expect(page.getByText('MEM-1 · 工作记忆')).toBeVisible();
  await expect(page.getByText('已验证共享记忆内容')).toBeVisible();

  await command(request, 'broken');
  await page.getByRole('button', { name: '重新读取记忆' }).click();
  await expect(page.getByRole('alert')).toContainText('记忆数据不可用');
  await expect(page.getByText('已验证共享记忆内容')).toHaveCount(0);

  await command(request, 'reset');
  await page.getByRole('button', { name: '重新读取记忆' }).click();
  await expect(page.getByText('暂无已验证的共享记忆。')).toBeVisible();
});

test('memory center refuses to show stale data when forbidden', async ({ page, request }) => {
  await command(request, 'memoryPopulated');
  await page.goto('/#memory');
  await expect(page.getByText('已验证共享记忆内容')).toBeVisible();
  await command(request, 'deny');
  await page.getByRole('button', { name: '重新读取记忆' }).click();
  await expect(page.getByRole('alert')).toContainText('无权读取记忆数据');
  await expect(page.getByText('已验证共享记忆内容')).toHaveCount(0);
});
