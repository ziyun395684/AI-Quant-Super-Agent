import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('audit center shows empty, chained reviews and unavailable states', async ({ page, request }) => {
  await page.goto('/#audit');
  await expect(page.getByRole('heading', { name: '独立审计' })).toBeVisible();
  await expect(page.getByText('暂无独立审计记录。')).toBeVisible();

  await command(request, 'auditPopulated');
  await page.getByRole('button', { name: '重新读取审计记录' }).click();
  await expect(page.getByText('SYNTH-REVIEW-1 · 拒绝')).toBeVisible();
  await expect(page.getByText('LEAKAGE_CHECK_FAILED')).toBeVisible();

  await command(request, 'broken');
  await page.getByRole('button', { name: '重新读取审计记录' }).click();
  await expect(page.getByRole('alert')).toContainText('独立审计记录不可用');
  await expect(page.getByText('SYNTH-REVIEW-1 · 拒绝')).toHaveCount(0);

  await command(request, 'reset');
  await page.getByRole('button', { name: '重新读取审计记录' }).click();
  await expect(page.getByText('暂无独立审计记录。')).toBeVisible();
});

test('audit center refuses to show stale data when forbidden', async ({ page, request }) => {
  await command(request, 'auditPopulated');
  await page.goto('/#audit');
  await expect(page.getByText('SYNTH-REVIEW-1 · 拒绝')).toBeVisible();
  await command(request, 'deny');
  await page.getByRole('button', { name: '重新读取审计记录' }).click();
  await expect(page.getByRole('alert')).toContainText('无权读取独立审计记录');
  await expect(page.getByText('SYNTH-REVIEW-1 · 拒绝')).toHaveCount(0);
});
