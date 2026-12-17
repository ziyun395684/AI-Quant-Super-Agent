import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('assets center shows empty, synthetic assets and unavailable states', async ({ page, request }) => {
  await page.goto('/#assets');
  await expect(page.getByRole('heading', { name: '研究资产' })).toBeVisible();
  await expect(page.getByText('尚未登记合成策略资产。')).toBeVisible();

  await command(request, 'assetsPopulated');
  await page.getByRole('button', { name: '重新读取资产' }).click();
  await expect(page.getByText('SYNTH-ASSET-1 · 合成复核')).toBeVisible();
  await expect(page.getByText('复核：SYNTH-REVIEW-1')).toBeVisible();

  await command(request, 'broken');
  await page.getByRole('button', { name: '重新读取资产' }).click();
  await expect(page.getByRole('alert')).toContainText('研究资产不可用');
  await expect(page.getByText('SYNTH-ASSET-1 · 合成复核')).toHaveCount(0);

  await command(request, 'reset');
  await page.getByRole('button', { name: '重新读取资产' }).click();
  await expect(page.getByText('尚未登记合成策略资产。')).toBeVisible();
});

test('assets center refuses to show stale data when forbidden', async ({ page, request }) => {
  await command(request, 'assetsPopulated');
  await page.goto('/#assets');
  await expect(page.getByText('SYNTH-ASSET-1 · 合成复核')).toBeVisible();
  await command(request, 'deny');
  await page.getByRole('button', { name: '重新读取资产' }).click();
  await expect(page.getByRole('alert')).toContainText('无权读取研究资产');
  await expect(page.getByText('SYNTH-ASSET-1 · 合成复核')).toHaveCount(0);
});
