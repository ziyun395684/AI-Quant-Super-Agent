import { expect, test, type Page } from '@playwright/test';

const configPath = '/api/v1/dashboard/model-config';
const reply = {
  ok: true, mode: 'OFFLINE', modelSource: 'TEST_TRANSPORT', model: 'fixture-model', revision: 2,
  testedAt: '2026-12-24T07:20:00Z', latencyMs: 7, statusCode: null, message: 'untrusted-fixture-text',
};

test.beforeEach(async ({ request }) => {
  const response = await request.post('/api/v1/dashboard/test/reset', {
    headers: { 'x-aqs-test': 'fixture-only' },
  });
  expect(response.ok()).toBe(true);
});

async function openCard(page: Page, id = 'A02') {
  await page.goto('/#models');
  const card = page.getByRole('article', { name: new RegExp('^' + id) });
  await card.getByRole('button', { name: '配置', exact: true }).click();
  return card;
}

test('v33_t12 offline POST sends only the persisted revision and mode', async ({ page, context }, info) => {
  const sent: unknown[] = [];
  await context.addCookies([{ url: 'http://127.0.0.1:15684', name: 'fixture', value: 'synthetic' }]);
  await page.route('**' + configPath + '/A02/test', async (route) => {
    const req = route.request();
    const headers = await req.allHeaders();
    sent.push([req.method(), headers['content-type'], headers.authorization, headers.cookie, req.postDataJSON()]);
    await route.fulfill({ json: reply });
  });
  const card = await openCard(page);
  await card.getByRole('button', { name: '测试连接' }).press('Enter');
  await expect.poll(() => sent.length).toBe(1);
  expect(sent).toEqual([['POST','application/json',undefined,undefined,{ mode: 'OFFLINE', revision: 2 }]]);
  await expect(card.getByRole('status')).toContainText('离线检查通过');
  await expect(card.getByRole('status')).toContainText('合成回环');
  await expect(page.getByRole('main')).not.toContainText(/连接成功|回退本地模板|untrusted-fixture-text/);
  await expect(page.getByRole('main')).toContainText('未验证密钥有效性和真实连通性');
  await page.screenshot({ path: info.outputPath('offline-success.png'), fullPage: true });
});

test('v33_t12 drafts block testing and keep the saved key masked', async ({ page }) => {
  const card = await openCard(page);
  const run = card.getByRole('button', { name: '测试连接' });
  const key = card.getByLabel(/API 密钥/);
  await expect(key).toHaveValue('');
  await expect(key).toHaveAttribute('placeholder', /\*\*\*\*4321.*留空保持不变/);
  await expect(run).toBeEnabled();
  await card.getByLabel('模型名称').fill('pending');
  await expect(run).toBeDisabled();
  await card.getByLabel('模型名称').fill('fixture-model');
  await expect(run).toBeEnabled();
  await key.fill('SYNTHETIC-ONLY');
  await expect(run).toBeDisabled();
  await key.clear();
  await card.getByLabel('清除已保存的密钥').check();
  await expect(run).toBeDisabled();
  await card.getByLabel('清除已保存的密钥').uncheck();
  await card.getByLabel('启用该角色模型').uncheck();
  await expect(run).toBeDisabled();
});

test('v33_t12 no stale result after editing while the check is running', async ({ page }) => {
  let count = 0;
  let release!: () => void;
  const hold = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**' + configPath + '/A02/test', async (route) => {
    count++;
    await hold;
    await route.fulfill({ json: reply });
  });
  const card = await openCard(page);
  const run = card.locator('.model-actions button').last();
  await run.evaluate((node: HTMLButtonElement) => { node.click(); node.click(); });
  await expect.poll(() => count).toBe(1);
  await expect(run).toBeDisabled();
  await card.getByLabel('模型名称').fill('pending');
  await card.getByLabel('模型名称').fill('fixture-model');
  release();
  await expect(run).toBeEnabled();
  await expect(card.getByRole('status')).toHaveCount(0);
  await expect(card.getByRole('alert')).toHaveCount(0);
  expect(count).toBe(1);
});

test('v33_t12 a stale revision never claims success', async ({ page }) => {
  await page.route('**' + configPath + '/A02/test', (route) => route.fulfill({ json: { ...reply, revision: 1 } }));
  const card = await openCard(page);
  await card.getByRole('button', { name: '测试连接' }).click();
  await expect(card.getByRole('alert')).toBeVisible();
  await expect(card).not.toContainText(/检查通过|连接成功|untrusted-fixture-text/);
});

test('v33_t12 replacing the route requires explicit key handling', async ({ page }) => {
  await page.route('**' + configPath, async (route) => {
    const snapshot = await (await route.fetch()).json();
    snapshot.providers.push({ ...snapshot.providers[0], id: 'other', label: '合成备选', baseUrl: 'https://other.example.test/v1' });
    await route.fulfill({ json: snapshot });
  });
  const card = await openCard(page);
  const save = card.getByRole('button', { name: '保存配置' });
  const run = card.getByRole('button', { name: '测试连接' });
  const clear = card.getByLabel('清除已保存的密钥');
  const key = card.getByLabel(/API 密钥/);
  await card.getByLabel('API Base URL').fill('https://different.example.test/v1');
  await expect(save).toBeDisabled();
  await expect(card).toContainText('清除旧密钥或输入新密钥');
  await clear.check();
  await expect(save).toBeDisabled();
  await card.getByLabel('启用该角色模型').uncheck();
  await expect(save).toBeEnabled();
  await clear.uncheck();
  await card.getByLabel('提供方').selectOption('other');
  await expect(run).toBeDisabled();
  await expect(save).toBeDisabled();
  await key.fill('SYNTHETIC-REPLACEMENT');
  await expect(save).toBeEnabled();
  await key.clear();
  await expect(save).toBeDisabled();
});

test('v33_t12 distinguish offline audits and preserve legacy records', async ({ page }, info) => {
  await page.route('**' + configPath + '/audits?*', async (route) => {
    const snapshot = await (await route.fetch()).json();
    const item = snapshot.audits[1];
    const detail = { ok: true, mode: 'OFFLINE', revision: 2, latencyMs: 7, statusCode: null };
    snapshot.audits = [
      { ...item, auditId: 201, agentId: 'A02', detail: { ...detail, modelSource: 'TEST_TRANSPORT', state: 'SETTLED' } },
      { ...item, auditId: 202, agentId: 'A03', detail: { ...detail, modelSource: 'NONE', state: 'CONFIG_ONLY' } },
      { ...item, auditId: 203, agentId: 'A02', detail: { ...detail, modelSource: 'TEST_TRANSPORT', state: 'UNKNOWN', ok: false } },
      { ...item, auditId: 204, agentId: 'A02', detail: { ...detail, modelSource: 'NONE', state: 'DENIED', ok: false } },
      { ...item, auditId: 205, agentId: 'A03', detail: { ...detail, modelSource: 'LOCAL_REAL' } },
      { ...item, auditId: 206, agentId: 'A02', detail: { ...detail, modelSource: 'TEST_TRANSPORT', stale: true } },
      item,
    ];
    snapshot.total = snapshot.audits.length;
    await route.fulfill({ json: snapshot });
  });
  await page.goto('/#model-audits');
  const rows = page.locator('.audit-list li');
  await expect(rows).toHaveCount(7);
  await expect(rows.nth(0)).toContainText(/离线检查.*合成回环.*通过/);
  await expect(rows.nth(1)).toContainText(/离线检查.*仅核对配置.*通过/);
  await expect(rows.nth(2)).toContainText('待核对');
  await expect(rows.nth(3)).toContainText('未执行');
  await expect(rows.nth(4)).not.toContainText(/成功|通过/);
  await expect(rows.nth(5)).toContainText('已过期');
  await expect(rows.nth(6)).toContainText(/连通测试.*成功.*HTTP 200/);
  await page.screenshot({ path: info.outputPath('offline-audit.png'), fullPage: true });
});

test('v33_t12 config-only requires saved enablement and a fresh revision', async ({ page }) => {
  const snapshot = await (await page.request.get(configPath)).json();
  const agent = snapshot.agents[1];
  Object.assign(agent, { configured: true, revision: 3, apiKeyConfigured: true, apiKeyHint: '****0001' });
  let saved: Record<string, unknown> | undefined;
  let sent: unknown;
  await page.route('**' + configPath, (route) => route.fulfill({ json: snapshot }));
  await page.route('**' + configPath + '/A03', async (route) => {
    expect(route.request().method()).toBe('PUT');
    saved = route.request().postDataJSON();
    Object.assign(agent, { enabled: true, revision: 4 });
    await route.fulfill({ json: agent });
  });
  await page.route('**' + configPath + '/A03/test', (route) => {
    sent = route.request().postDataJSON();
    return route.fulfill({ json: { ...reply, revision: 4, modelSource: 'NONE' } });
  });
  const card = await openCard(page, 'A03');
  const run = card.getByRole('button', { name: '测试连接' });
  await expect(run).toBeDisabled();
  await card.getByLabel('启用该角色模型').check();
  await expect(run).toBeDisabled();
  await card.getByRole('button', { name: '保存配置' }).click();
  await expect(card).toContainText('修订 4');
  expect(saved).toMatchObject({ enabled: true });
  expect(saved).not.toHaveProperty('api_key');
  expect(saved).not.toHaveProperty('clear_api_key');
  await expect(card.getByLabel(/API 密钥/)).toHaveValue('');
  await run.click();
  await expect(card.getByRole('status')).toContainText(/离线检查通过.*仅核对配置/);
  expect(sent).toEqual({ mode: 'OFFLINE', revision: 4 });
  await card.getByLabel('温度').fill('0.4');
  await expect(card.getByRole('status')).toHaveCount(0);
  await expect(run).toBeDisabled();
});

test('v33_t12 failure, unknown source and inconsistent replies never claim connectivity', async ({ page }) => {
  const bad = [
    { ok: false }, { ok: 'true' }, { modelSource: 'NONE' }, { modelSource: 'LOCAL_REAL' },
    { modelSource: 'EXTERNAL_AUTHORIZED' }, { modelSource: 'MOCK' }, { mode: 'REAL' },
    { revision: '2' }, { model: 'another-model' }, { latencyMs: -1 }, { testedAt: null },
    { statusCode: 200 }, { statusCode: 403 }, { mode: null },
  ];
  let count = 0;
  await page.route('**' + configPath + '/A02/test', (route) =>
    route.fulfill({ json: { ...reply, ...bad[count++] } }));
  const card = await openCard(page);
  for (const [index] of bad.entries()) {
    await card.getByRole('button', { name: '测试连接' }).click();
    await expect.poll(() => count).toBe(index + 1);
    await expect(card.getByRole('alert')).toBeVisible();
    await expect(card).not.toContainText(/检查通过|连接成功|untrusted-fixture-text/);
    await expect(card.getByRole('status')).toHaveCount(0);
  }
});

test('v33_t12 HTTP and transport errors are redacted and stale configuration locks testing', async ({ page }) => {
  let count = 0;
  await page.route('**' + configPath + '/A02/test', async (route) => {
    count++;
    if (count === 1) await route.abort();
    else if (count === 2) await route.fulfill({ status: 403, json: { detail: 'untrusted-fixture-text' } });
    else if (count === 3) await route.fulfill({ status: 200, contentType: 'application/json', body: '{' });
    else await route.fulfill({ status: 409, json: { detail: 'untrusted-fixture-text' } });
  });
  const card = await openCard(page);
  const run = card.getByRole('button', { name: '测试连接' });
  for (let i = 1; i <= 4; i++) {
    await run.click();
    await expect.poll(() => count).toBe(i);
    await expect(card.getByRole('alert')).toBeVisible();
    await expect(card).not.toContainText(/检查通过|连接成功|untrusted-fixture-text/);
  }
  await expect(run).toBeDisabled();
  await page.getByRole('button', { name: '重新读取配置' }).click();
  await expect(run).toBeEnabled();
  await expect(card.getByRole('alert')).toHaveCount(0);
});

test('v33_t12 late response after reload is discarded on narrow layout', async ({ page }, info) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const snapshot = await (await page.request.get(configPath)).json();
  let rev = 2;
  await page.route('**' + configPath, async (route) => {
    snapshot.agents[0].revision = rev++;
    await route.fulfill({ json: snapshot });
  });
  let release!: () => void;
  const hold = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**' + configPath + '/A02/test', async (route) => {
    await hold;
    await route.fulfill({ json: reply });
  });
  const card = await openCard(page);
  const request = page.waitForRequest('**' + configPath + '/A02/test');
  await card.getByRole('button', { name: '测试连接' }).click();
  await request;
  await page.getByRole('button', { name: '重新读取配置' }).click();
  await expect(card).toContainText('修订 3');
  release();
  await expect(card.getByRole('button', { name: '测试连接' })).toBeEnabled();
  await expect(card.getByRole('status')).toHaveCount(0);
  await expect(card.getByRole('alert')).toHaveCount(0);
  await expect(card.locator('.model-check-hint')).toContainText('仅离线检查');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: info.outputPath('offline-mobile.png'), fullPage: true });
});
