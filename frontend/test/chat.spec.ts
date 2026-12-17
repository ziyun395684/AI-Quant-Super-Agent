import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

const path = '/api/v1/dashboard/test/';
const headers = { 'x-aqs-test': 'fixture-only' };
async function command(request: APIRequestContext, name: string) {
  expect((await request.post(path + name, { headers })).ok()).toBe(true);
}

async function openChat(page: Page) {
  await page.goto('/');
  await expect(page.getByRole('region', { name: '公共群聊' })).toHaveCount(0);
  await page.getByRole('button', { name: '公共群聊' }).click();
  await expect(page.getByRole('region', { name: '公共群聊' })).toBeVisible();
}

test.beforeEach(async ({ request }) => command(request, 'reset'));

test('public chat starts collapsed and can be opened, collapsed and remembered', async ({
  page,
}) => {
  await page.goto('/');
  await expect(page.getByRole('region', { name: '公共群聊' })).toHaveCount(0);
  const compact = page.getByRole('button', { name: '公共群聊' });
  await expect(compact).toBeVisible();
  await expect(compact).toHaveAttribute('aria-expanded', 'false');

  await compact.click();
  const panel = page.getByRole('region', { name: '公共群聊' });
  await expect(panel).toBeVisible();
  const collapse = panel.getByRole('button', { name: '收起群聊' });
  await expect(collapse).toHaveAttribute('aria-expanded', 'true');

  await collapse.click();
  await expect(page.getByRole('region', { name: '公共群聊' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '公共群聊' })).toBeVisible();

  await page.reload();
  await expect(page.getByRole('region', { name: '公共群聊' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '公共群聊' })).toBeVisible();
});

test('floating public chat sends a server-identified message', async ({ page }) => {
  await openChat(page);
  const panel = page.getByRole('region', { name: '公共群聊' });
  await expect(page.getByText('暂无消息。')).toBeVisible();
  await expect(panel.getByText('群聊已连接')).toBeVisible();

  const input = page.getByLabel('群聊消息');
  await input.fill('你好，开始讨论');
  await page.getByRole('button', { name: '发送' }).click();

  await expect(page.getByText('你好，开始讨论')).toBeVisible();
  await expect(page.getByText('HUMAN-LOCAL')).toBeVisible();
  await expect(input).toHaveValue('');
});

test('chat loads the latest page and earlier history on demand', async ({ page, request }) => {
  await command(request, 'chatMany');
  await openChat(page);
  const log = page.getByRole('log');
  await expect(log.getByText('消息 60')).toBeVisible();
  await expect(log.getByText('消息 1', { exact: true })).toHaveCount(0);

  await page.getByRole('button', { name: '加载更早' }).click();
  await expect(log.getByText('消息 1', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '加载更早' })).toHaveCount(0);
});

test('a live WebSocket event appends one structured card without reload', async ({ page, request }) => {
  await openChat(page);
  await expect(
    page.getByRole('region', { name: '公共群聊' }).getByText('群聊已连接'),
  ).toBeVisible();
  const messages = page.getByRole('log');
  await command(request, 'chatReceive');

  await expect(messages.getByText('讨论结论已登记')).toBeVisible();
  await expect(messages.getByText('T-1')).toHaveCount(1);
  await expect(messages.getByText('task_card')).toBeVisible();
});

test('open state and draft survive navigation between centers', async ({ page }) => {
  await openChat(page);
  await page.getByLabel('群聊消息').fill('还没写完的草稿');
  await page.getByRole('link', { name: '历史回放' }).click();
  await expect(page.getByRole('heading', { name: '历史回放' })).toBeVisible();

  await expect(page.getByRole('region', { name: '公共群聊' })).toBeVisible();
  await expect(page.getByLabel('群聊消息')).toHaveValue('还没写完的草稿');
});

test('an expanded chat stays open after reload', async ({ page }) => {
  await openChat(page);
  await page.reload();
  await expect(page.getByRole('region', { name: '公共群聊' })).toBeVisible();
  await expect(page.getByRole('button', { name: '收起群聊' })).toBeVisible();
});
