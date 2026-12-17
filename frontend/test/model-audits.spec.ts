import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('model call audit page shows paginated records', async ({ page }) => {
  await page.goto('/#model-audits');
  await expect(page.getByRole('heading', { name: '调用记录' })).toBeVisible();
  await expect(page.getByRole('link', { name: '调用记录' })).toHaveAttribute('aria-current', 'page');
  await expect(page.locator('.audit-list li')).toHaveCount(10);
  await expect(page.locator('.audit-pager')).toContainText('第 1 / 2 页 · 共 12 条');
  const prev = page.getByRole('button', { name: '上一页' });
  const next = page.getByRole('button', { name: '下一页' });
  await expect(prev).toBeDisabled();
  await expect(page.locator('.audit-list li').first()).toContainText('A02');
  await expect(page.locator('.audit-list li').first()).toContainText('配置更新');

  await next.click();
  await expect(page.locator('.audit-pager')).toContainText('第 2 / 2 页 · 共 12 条');
  await expect(page.locator('.audit-list li')).toHaveCount(2);
  await expect(next).toBeDisabled();

  await prev.click();
  await expect(page.locator('.audit-pager')).toContainText('第 1 / 2 页 · 共 12 条');
});

test('model config page no longer embeds the audit list', async ({ page }) => {
  await page.goto('/#models');
  await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible();
  await expect(page.getByRole('heading', { name: '最近调用记录' })).toHaveCount(0);
  await expect(page.locator('.audit-list')).toHaveCount(0);
  await page.getByRole('link', { name: '调用记录' }).click();
  await expect(page.getByRole('heading', { name: '调用记录' })).toBeVisible();
});

test('model call audit page shows unavailable state and recovers on reload', async ({ page, request }) => {
  await command(request, 'broken');
  await page.goto('/#model-audits');
  await expect(page.getByRole('alert')).toContainText('调用记录暂不可用');
  await command(request, 'reset');
  await page.getByRole('button', { name: '重新读取调用记录' }).click();
  await expect(page.locator('.audit-list li')).toHaveCount(10);
});
