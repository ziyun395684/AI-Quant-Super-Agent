import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}
async function connections(request: APIRequestContext) {
  const reply = await request.get(path + 'stats', { headers });
  expect(reply.ok()).toBe(true);
  return (await reply.json() as Promise<{ connections: number }>).connections;
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('center refreshes only on its own invalidation and recovers when the event arrives', async ({ page, request }) => {
  await command(request, 'safetyPopulated');
  await page.goto('/#safety');
  await expect(page.getByText('控制状态：已停止')).toBeVisible();
  await expect.poll(() => connections(request)).toBe(1);

  await command(request, 'safetySilentChange');
  await page.waitForTimeout(200);
  await expect(page.getByText('控制状态：已停止')).toBeVisible();

  await command(request, 'foreignCenterEvent');
  await page.waitForTimeout(200);
  await expect(page.getByText('控制状态：已停止')).toBeVisible();

  await command(request, 'safetyChanged');
  await expect(page.getByText('控制状态：运行中')).toBeVisible();
  await expect(page.getByText('操作人：operator-2')).toBeVisible();
});

test('failed center refresh after an event drops stale data', async ({ page, request }) => {
  await command(request, 'safetyPopulated');
  await page.goto('/#safety');
  await expect(page.getByText('控制状态：已停止')).toBeVisible();
  await expect.poll(() => connections(request)).toBe(1);

  await command(request, 'safetyFailure');
  await expect(page.getByRole('alert')).toContainText('安全控制状态不可用');
  await expect(page.getByText('控制状态：已停止')).toHaveCount(0);
});

test('authorization close on the center stream hides data and stops refreshing', async ({ page, request }) => {
  await command(request, 'safetyPopulated');
  await page.goto('/#safety');
  await expect(page.getByText('控制状态：已停止')).toBeVisible();
  await expect.poll(() => connections(request)).toBe(1);

  await command(request, 'centerRevoke');
  await expect(page.getByRole('alert')).toContainText('无权读取安全控制状态');
  await expect(page.getByText('控制状态：已停止')).toHaveCount(0);
});
