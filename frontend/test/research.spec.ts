import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('research center shows empty, populated and unavailable states', async ({ page, request }) => {
  await page.goto('/#research');
  await expect(page.getByRole('heading', { name: '研究工作台' })).toBeVisible();
  await expect(page.getByText('尚未登记冻结协议或实验尝试。')).toBeVisible();

  await command(request, 'researchPopulated');
  await page.getByRole('button', { name: '重新读取研究数据' }).click();
  await expect(page.getByRole('heading', { name: 'SYNTH-LOCAL-PROTOCOL' })).toBeVisible();
  await expect(page.getByText(/SYNTH-ATTEMPT-1 .* 已完成/)).toBeVisible();
  await expect(page.getByText(/SYNTH-ATTEMPT-2 .* 进行中/)).toBeVisible();

  await command(request, 'broken');
  await page.getByRole('button', { name: '重新读取研究数据' }).click();
  await expect(page.getByRole('alert')).toContainText('研究数据不可用');
  await expect(page.getByText('SYNTH-LOCAL-PROTOCOL')).toHaveCount(0);

  await command(request, 'reset');
  await page.getByRole('button', { name: '重新读取研究数据' }).click();
  await expect(page.getByText('尚未登记冻结协议或实验尝试。')).toBeVisible();
});

test('research center refuses to show stale data when forbidden', async ({ page, request }) => {
  await command(request, 'researchPopulated');
  await page.goto('/#research');
  await expect(page.getByRole('heading', { name: 'SYNTH-LOCAL-PROTOCOL' })).toBeVisible();
  await command(request, 'deny');
  await page.getByRole('button', { name: '重新读取研究数据' }).click();
  await expect(page.getByRole('alert')).toContainText('无权读取研究数据');
  await expect(page.getByText('SYNTH-LOCAL-PROTOCOL')).toHaveCount(0);
});
