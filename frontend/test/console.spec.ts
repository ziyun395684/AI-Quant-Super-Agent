import { expect, test, type APIRequestContext } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}
async function stats(request: APIRequestContext) {
  const reply = await request.get(path + 'stats', { headers });
  expect(reply.ok()).toBe(true);
  return reply.json() as Promise<{ reads: number; connections: number }>;
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

for (const [width, height] of [[1920, 1080], [2560, 1440], [3840, 2160], [390, 844]] as const) {
  test(`responsive shell, empty state and keyboard navigation at ${width}x${height}`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.goto('/');
    await expect(page.getByRole('heading', { name: '研发总览' })).toBeVisible();
    await expect(page.getByText('服务未返回研究项目或进行中实验。')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    const replay = page.getByRole('link', { name: '历史回放' });
    await replay.focus();
    await page.keyboard.press('Enter');
    await expect(replay).toHaveAttribute('aria-current', 'page');
    await expect(page.getByRole('heading', { name: '历史回放' })).toBeVisible();
    await expect(page.getByText('该中心尚未接入业务服务。')).toBeVisible();
    await page.goBack();
    await expect(page.getByRole('heading', { name: '研发总览' })).toBeVisible();
  });
}

test('loading then empty from an actual delayed HTTP response', async ({ page, request }) => {
  await command(request, 'delayed');
  await page.goto('/');
  await expect(page.getByText('正在读取研发快照…')).toBeVisible();
  await expect(page.getByRole('button', { name: '重新读取快照' })).toBeDisabled();
  await expect(page.getByText('服务未返回研究项目或进行中实验。')).toBeVisible();
});

test('HTTP and malformed responses never show zeros, real retry restores snapshot', async ({ page, request }) => {
  await command(request, 'broken');
  await page.goto('/');
  await expect(page.getByRole('alert')).toContainText('研发快照不可用');
  await expect(page.locator('dd')).toHaveCount(0);
  await command(request, 'malformed');
  const reload = page.getByRole('button', { name: '重新读取快照' });
  await reload.click();
  await expect(page.getByRole('alert')).toContainText('研发快照不可用');
  await expect(page.locator('dd')).toHaveCount(0);
  await command(request, 'empty');
  await reload.click();
  await expect(page.getByText('服务未返回研究项目或进行中实验。')).toBeVisible();
});

test('denied HTTP shows neither data nor a subscribed channel', async ({ page, request }) => {
  await command(request, 'deny');
  await page.goto('/');
  await expect(page.getByRole('alert')).toHaveText('无权读取研发快照。');
  await expect(page.locator('dd')).toHaveCount(0);
  expect(await stats(request)).toEqual({ reads: 1, connections: 0 });
});

test('real socket drop resyncs and duplicate events coalesce, revocation removes old data', async ({ page, request }) => {
  await page.goto('/');
  await expect(page.getByText('事件通道已连接')).toBeVisible();
  await expect.poll(() => stats(request)).toEqual({ reads: 2, connections: 1 });
  await command(request, 'disconnect');
  await expect(page.getByText('事件通道断开，快照可能过期')).toBeVisible();
  await expect(page.getByText('服务快照修订号：2')).toBeVisible();
  await expect(page.locator('dd').first()).toHaveText('2');
  expect(await stats(request)).toEqual({ reads: 3, connections: 1 });
  await command(request, 'update');
  await expect(page.locator('dd').first()).toHaveText('4');
  expect(await stats(request)).toEqual({ reads: 4, connections: 1 });
  await command(request, 'revoke');
  await expect(page.getByRole('alert')).toHaveText('无权读取研发快照。');
  await expect(page.locator('dd')).toHaveCount(0);
  await expect.poll(() => stats(request)).toEqual({ reads: 4, connections: 0 });
});

test('an older reconnect response cannot roll the displayed revision backward', async ({ page, request }) => {
  await page.goto('/');
  await expect(page.getByText('服务快照修订号：1')).toBeVisible();
  await expect.poll(() => stats(request)).toEqual({ reads: 2, connections: 1 });
  await command(request, 'staleOnReconnect');
  await expect(page.getByRole('alert')).toContainText('研发快照不可用');
  await expect(page.locator('dd')).toHaveCount(0);
  await expect(page.getByText('服务快照修订号：0')).toHaveCount(0);
  expect(await stats(request)).toEqual({ reads: 3, connections: 1 });
});

test('socket handshake does not mark the previous snapshot current before resync', async ({ page, request }) => {
  await page.goto('/');
  await expect(page.getByText('事件通道已连接', { exact: true })).toBeVisible();
  await command(request, 'holdOnReconnect');
  await expect.poll(() => stats(request)).toEqual({ reads: 3, connections: 1, held: 1 });
  await expect(page.getByText('正在同步快照，现有数据可能过期')).toBeVisible();
  await expect(page.getByText('事件通道已连接', { exact: true })).toHaveCount(0);
  await expect(page.getByText('服务快照修订号：1')).toBeVisible();
  await command(request, 'release');
  await expect(page.getByText('服务快照修订号：2')).toBeVisible();
  await expect(page.getByText('事件通道已连接', { exact: true })).toBeVisible();
});

test('revocation while resyncing never restores a delayed snapshot', async ({ page, request }) => {
  await page.goto('/');
  await expect(page.getByText('事件通道已连接', { exact: true })).toBeVisible();
  await command(request, 'holdOnReconnect');
  await expect.poll(() => stats(request)).toEqual({ reads: 3, connections: 1, held: 1 });
  await command(request, 'revoke');
  await expect(page.getByRole('alert')).toHaveText('无权读取研发快照。');
  await command(request, 'release');
  await expect(page.locator('dd')).toHaveCount(0);
  await expect(page.getByRole('alert')).toHaveText('无权读取研发快照。');
  await expect.poll(() => stats(request)).toEqual({ reads: 3, connections: 0 });
});

test('transient snapshot failure recovers without reconnect or a new invalidation', async ({ page, request }) => {
  await page.goto('/');
  await expect.poll(() => stats(request)).toEqual({ reads: 2, connections: 1 });
  await command(request, 'brokenOnce');
  await command(request, 'update');
  await expect(page.getByRole('alert')).toContainText('研发快照不可用');
  await expect(page.getByText('服务快照修订号：2')).toBeVisible();
  await expect(page.getByText('事件通道已连接', { exact: true })).toBeVisible();
  await expect.poll(() => stats(request)).toEqual({ reads: 4, connections: 1 });
});

test('persistent snapshot 503 stops retrying and hides stale values', async ({ page, request }) => {
  await page.clock.install();
  await page.goto('/');
  await expect.poll(() => stats(request)).toEqual({ reads: 2, connections: 1 });
  await command(request, 'broken');
  await command(request, 'update');
  await expect.poll(() => stats(request)).toEqual({ reads: 5, connections: 1 });
  await expect(page.getByText('事件通道已建立，快照同步失败')).toBeVisible();
  await expect(page.locator('dd')).toHaveCount(0);
  // While the socket remains idle no fourth attempt may be issued.
  await expect(page.getByText('事件通道已连接', { exact: true })).toHaveCount(0);
  await page.clock.runFor(6000);
  expect(await stats(request)).toEqual({ reads: 5, connections: 1 });
});

test('HTTP denial during bounded retry clears the channel and stops requests', async ({ page, request }) => {
  await page.clock.install();
  await page.goto('/');
  await expect.poll(() => stats(request)).toEqual({ reads: 2, connections: 1 });
  await command(request, 'brokenThenDeny');
  await command(request, 'update');
  await expect(page.getByRole('alert')).toHaveText('无权读取研发快照。');
  await expect(page.locator('dd')).toHaveCount(0);
  await expect.poll(() => stats(request)).toEqual({ reads: 4, connections: 0 });
  await page.clock.runFor(9000);
  expect(await stats(request)).toEqual({ reads: 4, connections: 0 });
});


test('a lagging snapshot catches up to the notified revision without a new notice', async ({ page, request }) => {
  await page.goto('/');
  await expect(page.getByText('事件通道已连接', { exact: true })).toBeVisible();
  await command(request, 'lagOnce');
  await command(request, 'update');
  await expect(page.getByRole('alert')).toContainText('研发快照不可用');
  await expect(page.getByText('901', { exact: true })).toHaveCount(0);
  await expect(page.getByText('服务快照修订号：2')).toBeVisible();
  await expect(page.getByText('事件通道已连接', { exact: true })).toBeVisible();
  expect(await stats(request)).toEqual({ reads: 4, connections: 1 });
});

test('persistent snapshot lag exhausts its bounded retries without showing old values', async ({ page, request }) => {
  await page.clock.install();
  await page.goto('/');
  await expect(page.getByText('事件通道已连接', { exact: true })).toBeVisible();
  await command(request, 'lag');
  await command(request, 'update');
  await expect.poll(() => stats(request)).toEqual({ reads: 5, connections: 1 });
  await expect(page.getByText('事件通道已建立，快照同步失败')).toBeVisible();
  await expect(page.locator('dd')).toHaveCount(0);
  await page.clock.runFor(6000);
  expect(await stats(request)).toEqual({ reads: 5, connections: 1 });
});
