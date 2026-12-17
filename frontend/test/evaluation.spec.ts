import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('evaluation center shows empty, ranked metrics and unavailable states', async ({ page, request }) => {
  await page.goto('/#evaluation');
  await expect(page.getByRole('heading', { name: '回测评价' })).toBeVisible();
  await expect(page.getByText('暂无回测评价记录。')).toBeVisible();

  await command(request, 'evaluationPopulated');
  await page.getByRole('button', { name: '重新读取回测评价' }).click();
  await expect(page.getByText('#1 · SYNTH-LOCAL-PROTOCOL / SYNTH-LOCAL-ATTEMPT')).toBeVisible();
  await expect(page.getByText('总收益率：20.00% · 最大回撤：5.00% · 累计手续费：200')).toBeVisible();

  await command(request, 'broken');
  await page.getByRole('button', { name: '重新读取回测评价' }).click();
  await expect(page.getByRole('alert')).toContainText('回测评价不可用');
  await expect(page.getByText('#1 · SYNTH-LOCAL-PROTOCOL / SYNTH-LOCAL-ATTEMPT')).toHaveCount(0);

  await command(request, 'reset');
  await page.getByRole('button', { name: '重新读取回测评价' }).click();
  await expect(page.getByText('暂无回测评价记录。')).toBeVisible();
});

test('evaluation center refuses to show stale data when forbidden', async ({ page, request }) => {
  await command(request, 'evaluationPopulated');
  await page.goto('/#evaluation');
  await expect(page.getByText('#1 · SYNTH-LOCAL-PROTOCOL / SYNTH-LOCAL-ATTEMPT')).toBeVisible();
  await command(request, 'deny');
  await page.getByRole('button', { name: '重新读取回测评价' }).click();
  await expect(page.getByRole('alert')).toContainText('无权读取回测评价');
  await expect(page.getByText('#1 · SYNTH-LOCAL-PROTOCOL / SYNTH-LOCAL-ATTEMPT')).toHaveCount(0);
});
