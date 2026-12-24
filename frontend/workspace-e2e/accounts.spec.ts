import { expect, test, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { resolve } from 'node:path';

const signIn = (page: Page, name: string) => page.getByRole('button', { name, exact: true });

async function capture(page: Page, name: string) {
  for (const field of await page.locator('input[type=password]').all()) {
    if (await field.inputValue()) throw new Error('Screenshot refused while sensitive fields are populated');
  }
  await page.screenshot({ path: resolve(process.env.AQS_BROWSER_RUN!, name + '.png'),
    mask: [page.locator('input[type=password]')], maskColor: '#0b1725' });
}

test.beforeEach(async ({ context, baseURL }) => {
  await context.route('**/*', route =>
    new URL(route.request().url()).origin === baseURL ? route.continue() : route.abort());
});

test('A02 本机引导、只读预检、陈旧结果和禁止调用', async ({ page }) => {
  const id = randomUUID().slice(0, 8);
  await page.setViewportSize({width: 1440, height: 940});
  await page.goto('/');
  await signIn(page, '注册账号').click();
  await page.getByLabel('用户名', {exact:true}).fill('flash_' + id);
  await page.getByLabel('密码', {exact:true}).fill('test-only-' + randomUUID());
  await page.getByLabel('我已阅读并同意以上告知').check();
  await signIn(page, '创建账号').click();
  await signIn(page, '模型配置').click();
  await signIn(page, '其他角色与高级设置').click();
  const a02 = page.getByRole('article', {name: /^A02/});
  const guide = page.getByRole('region', {name:'DeepSeek Flash 配置引导'});
  const verify = signIn(page, '预检已保存的 A02');
  await a02.getByRole('button', {name:'配置', exact:true}).click();
  await expect(a02.getByLabel('模型名称')).toHaveValue('deepseek-flash');
  await expect(a02.getByLabel('API Base URL')).toHaveValue('https://api.deepseek.com');
  await expect(a02.getByLabel(/超时/)).toHaveValue('30');
  await verify.click();
  await expect(guide.getByRole('status')).toContainText('尚未保存');
  const checks: string[] = [];
  page.on('request', req => {
    const path = new URL(req.url()).pathname;
    if (path.includes('/flash-preflight') || path.endsWith('/test') || path.includes('/completions')) {
      checks.push(req.method() + ' ' + path);
    }
  });
  await a02.getByLabel(/API 密钥/).fill('synthetic-test-' + id);
  await a02.getByLabel('启用该角色模型').check();
  await a02.getByRole('button', {name:'保存配置'}).click();
  await expect(a02.getByText('密钥 已配置', {exact:true})).toBeVisible();
  await expect(a02.getByLabel(/API 密钥/)).toHaveValue('');
  await verify.click();
  await expect(guide.getByRole('status')).toContainText('版本一致');
  await expect(guide.getByRole('status')).toContainText('未授权真实调用');
  expect(checks).toEqual(['GET /api/workspace/flash-preflight']);
  await guide.scrollIntoViewIfNeeded();
  await capture(page, 'flash-ready');
  await page.setViewportSize({width:390, height:844});
  await guide.scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await capture(page, 'flash-narrow');
  await a02.getByLabel(/超时/).fill('31');
  await expect(guide.getByRole('status')).toHaveCount(0);
  await a02.getByRole('button', {name:'保存配置'}).click();
  await expect(a02.getByText(/修订 2/)).toBeVisible();
  await verify.click();
  await expect(guide.getByRole('status')).toContainText('30 秒以内');
  await page.route('**/api/workspace/flash-preflight', route =>
    route.fulfill({json:{configuration:'MATCH', authorized:true}}));
  await verify.click();
  await expect(guide.getByRole('alert')).toContainText('无法核实');
});

test('独立界面在切换账户时清空状态，管理员对比策略与访问模型概览', async ({ page }) => {
  const id = randomUUID().slice(0, 8);
  const alice = 'alpha_' + id;
  const bob = 'beta_' + id;
  const trend = '趋势观察 ' + id;
  const mean = '均值观察 ' + id;
  const password = 'test-only-' + id + '-account';
  const adminPassword = process.env.AQS_WORKSPACE_TEST_PASSWORD;
  if (!adminPassword) throw new Error('Require isolated synthetic admin fixture');
  const button = (name: string) => signIn(page, name);
  const label = (name: string) => page.getByLabel(name, { exact: true });
  // For a prefilled textarea, label text also contains the stored code. Select the control by role.
  const editor = page.getByRole('textbox', {name: /^策略代码/});
  const noOverflow = async () => {
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  };
  const register = async (name: string) => {
    await button('注册账号').click();
    await label('用户名').fill(name);
    await label('密码').fill(password);
    await expect(button('创建账号')).toBeDisabled();
    await expect(page.getByText(/管理员.*策略/).first()).toBeVisible();
    await label('我已阅读并同意以上告知').check();
    await button('创建账号').click();
    await button('我的策略').click();
    await expect(page.getByRole('heading', {name: '我的策略'})).toBeVisible();
    await expect(button('刷新列表')).toBeEnabled();
    await expect(button('策略排行')).toHaveCount(0);
  };
  const create = async (title: string, code: string, score: string) => {
    await button('新建策略').click();
    await label('策略名称').fill(title);
    await editor.fill(code);
    await label('因子公式').fill('momentum_20');
    await label('参数说明').fill('window=20');
    await label('回测结果').fill('合成观察记录');
    await label('研究过程').fill('首次试验');
    await label('长期记忆').fill('保留出样核对');
    await label('收益率（%）').fill(score);
    await label('最大回撤（%）').fill('3');
    await label('夏普比率').fill('1.2');
    await button('保存策略').click();
    await expect(page.getByRole('heading', {name: title, exact: true})).toBeVisible();
  };
  const logout = async () => {
    await button('退出登录').click();
    await expect(button('登录')).toBeEnabled();
  };
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.name));
  await page.setViewportSize({width: 1440, height: 940});
  await page.goto('/');
  await expect(button('注册账号')).toBeVisible();
  await capture(page, 'workspace-login');
  await register(alice);
  await create(trend, 'return close_alpha', '6');
  console.log('Workspace: first strategy saved');
  await button('新增版本').click();
  await expect(editor).toHaveValue('return close_alpha');
  await editor.fill('return close_alpha_v2');
  await button('保存版本').click();
  await expect(page.getByText('return close_alpha_v2', {exact: true})).toBeVisible();
  await button('版本 1').click();
  await expect(page.getByText('return close_alpha', {exact: true})).toBeVisible();
  console.log('Workspace: both versions read');
  await button('模型配置').click();
  await button('其他角色与高级设置').click();
  const a02 = page.getByRole('article', {name: /^A02/});
  await a02.getByRole('button', {name: '配置', exact: true}).click();
  await a02.getByLabel('提供方').first().selectOption('deepseek');
  await a02.getByLabel('模型名称').fill('deepseek-flash');
  await a02.getByLabel('API Base URL').fill('https://api.deepseek.com/v1');
  await a02.getByLabel(/API 密钥/).fill('synthetic-credential-' + id);
  await a02.getByLabel('启用该角色模型').check();
  await a02.getByRole('button', {name: '保存配置'}).click();
  await expect(a02.getByText('密钥 已配置', {exact: true})).toBeVisible();
  await expect(a02.getByLabel(/API 密钥/)).toHaveValue('');
  await a02.getByRole('button', {name: '测试连接'}).click();
  await expect(a02.getByText(/离线检查通过/)).toBeVisible({timeout: 20000});
  console.log('Workspace: offline model check finished');
  await noOverflow();
  await logout();
  await page.setViewportSize({width: 390, height: 844});
  await register(bob);
  await expect(page.getByText(trend,{exact: true})).toHaveCount(0);
  await button('模型配置').click();
  await button('其他角色与高级设置').click();
  await expect(a02.getByText('无密钥', {exact: true})).toBeVisible();
  await button('我的策略').click();
  await create(mean, 'return beta_only', '9');
  console.log('Workspace: second account isolated');
  await noOverflow();
  await logout();
  await label('用户名').fill('superadmin');
  await label('密码').fill(adminPassword);
  await button('登录').click();
  await button('策略排行').click();
  await expect(button(mean)).toBeVisible();
  await noOverflow();
  await page.setViewportSize({width: 1280, height: 820});
  await label('搜索策略或用户名').fill(alice);
  await expect(button(trend)).toBeVisible();
  await expect(button(mean)).toHaveCount(0);
  await label('搜索策略或用户名').fill('');
  await label('对比 ' + mean).check();
  await label('对比 ' + trend).check();
  await expect(page.getByRole('heading',{name:'策略对比'})).toBeVisible();
  await capture(page, 'workspace-ranking');
  console.log('Workspace: rank and comparison visible');
  await button(trend).click();
  await expect(page.getByText('return close_alpha_v2', {exact: true})).toBeVisible();
  await expect(page.getByText('保留出样核对', {exact: true})).toBeVisible();
  await expect(button('新增版本')).toHaveCount(0);
  await button('用户研究').click();
  await button('查看模型 ' + alice).click();
  await expect(page.getByText('deepseek-flash',{exact:true}).first()).toBeVisible();
  await expect(page.locator('input[type=password]')).toHaveCount(0);
  await expect(button('保存配置')).toHaveCount(0);
  await button('访问审计').click();
  await expect(page.locator('tbody tr').first()).toBeVisible();
  console.log('Workspace: read-only access and audit visible');
  await noOverflow();
  await page.reload();
  await expect(button('登录')).toBeVisible();
  await expect(button('访问审计')).toHaveCount(0);
  expect(errors).toHaveLength(0);
});

test('页面收到 401 后清空会话（前端故障注入）', async ({page}) => {
  const button = (name: string) => signIn(page, name);
  await page.goto('/');
  await button('注册账号').click();
  await page.getByLabel('用户名', {exact:true}).fill('expire_' + randomUUID().slice(0,8));
  await page.getByLabel('密码', {exact:true}).fill('test-only-' + randomUUID());
  await page.getByLabel('我已阅读并同意以上告知').check();
  await button('创建账号').click();
  await button('我的策略').click();
  await expect(button('新建策略')).toBeVisible();
  await expect(button('刷新列表')).toBeEnabled();
  // UI-only fault injection. Real logout and account isolation are exercised separately.
  await page.route('**/api/workspace/strategies', async route => {
    await route.fulfill({status: 401, json: {detail: '模拟会话失效'}});
  }, { times:1 });
  await button('刷新列表').click();
  await expect(button('登录')).toBeVisible();
  await expect(button('新建策略')).toHaveCount(0);
});

test('本机合成研究归档两轮代码，只读回看和管理员合成用量', async ({page}) => {
  const button = (name: string) => signIn(page, name);
  const name = 'lab_' + randomUUID().slice(0,8);
  const adminPassword = process.env.AQS_WORKSPACE_TEST_PASSWORD;
  if (!adminPassword) throw new Error('Require isolated synthetic admin fixture');
  await page.setViewportSize({width: 1440, height: 940});
  await page.goto('/');
  await button('注册账号').click();
  await page.getByLabel('用户名', {exact:true}).fill(name);
  await page.getByLabel('密码', {exact:true}).fill('test-only-' + randomUUID());
  await page.getByLabel('我已阅读并同意以上告知').check();
  await button('创建账号').click();
  await button('我的策略').click();
  await button('运行合成研究').click();
  await expect(button('版本 2')).toHaveAttribute('aria-pressed', 'true', {timeout: 90000});
  const code = page.locator('article').filter({has: page.getByRole('heading', {name:'策略代码'})}).locator('pre');
  await expect(code).toContainText('PARAMETERS = ');
  await expect(button('新增版本')).toHaveCount(0);
  await capture(page, 'workspace-synthetic');
  await button('版本 1').click();
  await expect(button('版本 1')).toHaveAttribute('aria-pressed', 'true');
  await expect(code).toContainText('PARAMETERS = ');
  await expect(button('新增版本')).toHaveCount(0);
  await button('模型用量').click();
  await expect(page.getByText('合成研究 · MOCK', {exact:true})).toBeVisible();
  await expect(page.getByText('8 次', {exact:true})).toBeVisible();
  await expect(page.getByText('合成回环', {exact:true})).toHaveCount(0);
  await button('退出登录').click();
  await page.getByLabel('用户名', {exact:true}).fill('superadmin');
  await page.getByLabel('密码', {exact:true}).fill(adminPassword);
  await button('登录').click();
  await button('用户研究').click();
  const row = page.getByRole('row').filter({has:button('查看模型 ' + name)});
  const cells = row.getByRole('cell');
  await expect(cells.nth(1)).toHaveText('1');
  await expect(cells.nth(2)).toHaveText('2');
  await expect(cells.nth(4)).toHaveText(/^[1-9]\d*$/);
  await expect(cells.nth(6)).toHaveText('0');
  await capture(page, 'workspace-accounts');
  await button('退出登录').click();
});

async function newUser(page: Page) {
  const name = 'usage_' + randomUUID().slice(0, 8);
  await signIn(page, '注册账号').click();
  await page.getByLabel('用户名', {exact:true}).fill(name);
  await page.getByLabel('密码', {exact:true}).fill('test-only-' + randomUUID());
  await page.getByLabel('我已阅读并同意以上告知').check();
  await signIn(page, '创建账号').click();
  await signIn(page, '模型用量').click();
  await expect(page.getByText('暂无用量记录')).toBeVisible();
  return name;
}

test('合成用量持久累加、分账号查看与只读管理', async ({page}) => {
  const adminPassword = process.env.AQS_WORKSPACE_TEST_PASSWORD;
  if (!adminPassword) throw new Error('Require isolated synthetic admin fixture');
  const button = (name: string) => signIn(page, name);
  const value = (text: string) => page.getByText(text, {exact:true});
  const requests: string[] = [];
  page.on('request', request => {
    if (request.method() === 'POST' && request.url().endsWith('/usage/example')) {
      requests.push(request.postData() ?? '');
    }
  });
  await page.setViewportSize({width:1440, height:940});
  await page.goto('/');
  const first = await newUser(page);
  await button('合成用量演示').click();
  for (const item of ['本地演示', 'deepseek-flash', 'A02', '1 次', '1,000', '200', '1,200',
    '400', '600', '¥0.00100800', '任务 example', '费率版本 example-v1']) {
    await expect(value(item)).toBeVisible();
  }
  await capture(page, 'usage-personal');
  await button('合成用量演示').click();
  await expect(value('2 次')).toBeVisible();
  await expect(value('¥0.00201600')).toBeVisible();
  await button('刷新用量').click();
  await expect(value('2,400')).toBeVisible();
  await page.setViewportSize({width:390, height:844});
  await expect(value('¥0.00201600')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  expect(await page.getByRole('navigation').evaluate(nav => nav.clientHeight)).toBeLessThan(100);
  await capture(page, 'usage-narrow');
  await button('退出登录').click();
  const second = await newUser(page);
  await expect(value('deepseek-flash')).toHaveCount(0);
  await button('退出登录').click();
  await page.setViewportSize({width:1280, height:820});
  await page.getByLabel('用户名', {exact:true}).fill('superadmin');
  await page.getByLabel('密码', {exact:true}).fill(adminPassword);
  await button('登录').click();
  await button('用户研究').click();
  await button('查看用量 ' + first).click();
  await expect(value(first + ' 的模型用量')).toBeVisible();
  await expect(value('¥0.00201600')).toBeVisible();
  await expect(button('合成用量演示')).toHaveCount(0);
  await capture(page, 'usage-admin');
  await button('← 返回用户研究').click();
  await button('查看用量 ' + second).click();
  await expect(value('暂无用量记录')).toBeVisible();
  await expect(value('deepseek-flash')).toHaveCount(0);
  await expect(button('合成用量演示')).toHaveCount(0);
  expect(requests).toEqual(['{}', '{}']);
  await button('退出登录').click();
});

test('用量读取失败与用量未知、未计价的展示（前端故障注入）', async ({page}) => {
  const button = (name: string) => signIn(page, name);
  await page.goto('/');
  await newUser(page);
  await page.route('**/api/workspace/usage', route => route.fulfill({
    status: 403, json: {detail: '模拟无权访问'},
  }), {times: 1});
  await button('刷新用量').click();
  await expect(page.getByRole('alert')).toContainText('没有此权限');
  await expect(button('合成用量演示')).toBeDisabled();
  await page.route('**/api/workspace/usage', route => route.fulfill({json: {rows: [{
    source: 'TEST_TRANSPORT', day: '2026-12-24', task: 'sample', model: 'mock', role: 'A02',
    calls: 1, unknownCalls: 1, unpricedCalls: 0, inputTokens: null, outputTokens: null,
    totalTokens: null, cacheHitTokens: null, cacheMissTokens: null, estimatedCny: null, priceVersion: null,
  }, {
    source: 'TEST_TRANSPORT', day: '2026-12-24', task: 'sample2', model: 'mock', role: 'A03',
    calls: 1, unknownCalls: 0, unpricedCalls: 1, inputTokens: 120, outputTokens: 50,
    totalTokens: 170, cacheHitTokens: null, cacheMissTokens: null, estimatedCny: null, priceVersion: null,
  }]}}), {times: 1});
  await button('刷新用量').click();
  await expect(page.getByText('用量未知 1 次')).toBeVisible();
  await expect(page.getByText('未计价 1 次')).toBeVisible();
  await expect(page.getByText('合成回环', {exact:true})).toHaveCount(2);
  await expect(page.getByText('170', {exact:true})).toBeVisible();
  await expect(page.getByText(/^¥/)).toHaveCount(0);
  await button('刷新用量').click();
  await expect(page.getByText('暂无用量记录')).toBeVisible();
  await expect(page.getByText('170', {exact:true})).toHaveCount(0);
  let writes = 0;
  await page.route('**/api/workspace/usage/example', async route => {
    writes++;
    await route.abort('connectionfailed');
  });
  await button('合成用量演示').click();
  await expect(page.getByRole('alert')).toContainText('请刷新用量确认演示记录');
  await expect(button('合成用量演示')).toBeDisabled();
  await button('刷新用量').click();
  await expect(button('合成用量演示')).toBeEnabled();
  expect(writes).toBe(1);
  await page.route('**/api/workspace/usage', route => route.fulfill({
    json: {rows: [{source: 'MOCK', calls: 1, estimatedCny: 0}]},
  }), {times: 1});
  await button('刷新用量').click();
  await expect(page.getByRole('alert')).toContainText('无法核对用量数据');
  await expect(button('合成用量演示')).toBeDisabled();
});
