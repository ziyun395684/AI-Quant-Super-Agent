import { expect, test } from '@playwright/test';

test.beforeEach(async ({ request }) => {
  const response = await request.post('/api/v1/dashboard/test/reset', {
    headers: { 'x-aqs-test': 'fixture-only' },
  });
  expect(response.ok()).toBe(true);
});

test('model config cards stay collapsed until configured', async ({ page }) => {
  await page.goto('/#models');
  await expect(page.getByRole('heading', { name: '模型配置' })).toBeVisible();

  const configured = page.locator('.model-card', { hasText: 'A02' });
  const unconfigured = page.locator('.model-card', { hasText: 'A03' });
  await expect(configured).toContainText('自定义 OpenAI 兼容端点 · 模型 fixture-model · https://api.example.test/v1');
  await expect(unconfigured).toContainText('尚未配置');
  await expect(page.getByLabel('API 密钥（仅本地加密保存）')).toHaveCount(0);
  await expect(page.getByRole('button', { name: '保存配置' })).toHaveCount(0);

  const toggle = configured.locator('.model-toggle');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(toggle).toHaveText('配置');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(toggle).toHaveText('收起');
  await expect(configured.locator('.model-details')).toBeVisible();
  await expect(configured.getByLabel('API 密钥（仅本地加密保存）')).toBeVisible();
  await expect(configured.getByRole('button', { name: '保存配置' })).toBeVisible();
  await expect(unconfigured.locator('.model-details')).toHaveCount(0);

  const unconfiguredToggle = unconfigured.locator('.model-toggle');
  await unconfiguredToggle.click();
  await expect(unconfigured.locator('.model-details')).toBeVisible();
  await expect(unconfigured.getByRole('button', { name: '测试连接' })).toBeDisabled();
  await expect(configured.locator('.model-details')).toBeVisible();

  await toggle.click();
  await expect(configured.locator('.model-details')).toHaveCount(0);
  await expect(configured).toContainText('自定义 OpenAI 兼容端点 · 模型 fixture-model');
});

test('model config page keeps unavailable state without leaking stale cards', async ({ page, request }) => {
  await request.post('/api/v1/dashboard/test/broken', { headers: { 'x-aqs-test': 'fixture-only' } });
  await page.goto('/#models');
  await expect(page.getByRole('alert')).toContainText('模型配置暂不可用');
  await expect(page.locator('.model-card')).toHaveCount(0);
  await expect(page.locator('.audit-list')).toHaveCount(0);
});
