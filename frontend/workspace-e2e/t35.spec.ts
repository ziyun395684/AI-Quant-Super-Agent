import { expect, test } from '@playwright/test';
import { isDeepStrictEqual } from 'node:util';
import { resolve } from 'node:path';

const endpoint = '/api/workspace/t35-reports';
const meanings: Record<string, string> = {
  FIRST: '首次研究', LOSS: '亏损', LAG: '跑输基准', LEAD: '跑赢基准', FLAT: '持平', NO_FILL: '未成交',
};
function decimal(n: number, scale: number) {
  const digits = String(Math.abs(n)).padStart(scale + 1, '0');
  return (n < 0 ? '-' : '') + digits.slice(0, -scale) + '.' + digits.slice(-scale);
}

test('本人双轮报告与宿主原件一致，换号与平台排行均隔离', async ({ page, context, baseURL }) => {
  const expected = JSON.parse(process.env.AQS_T35_EXPECTED!);
  const failures: string[] = [];
  const button = (name: string) => page.getByRole('button', {name, exact: true});
  const panel = page.getByRole('region', {name: '股票双轮研究报告'});
  let reads = 0;
  await context.route('**/*', route => new URL(route.request().url()).origin === baseURL
    ? route.continue() : route.abort());
  page.on('pageerror', error => failures.push(error.name));
  page.on('request', req => {
    const url = new URL(req.url());
    if (url.origin !== baseURL) failures.push('unexpected origin');
    if (url.pathname === endpoint) {
      reads++;
      if (req.method() !== 'GET' || url.search || !req.headers().authorization) failures.push('scope');
    }
    if (req.method() !== 'GET' && !['/api/workspace/login','/api/workspace/logout'].includes(url.pathname))
      failures.push('unexpected write');
  });
  async function login(name: string, password: string) {
    await page.getByLabel('用户名', {exact: true}).fill(name);
    await page.getByLabel('密码', {exact: true}).fill(password);
    await button('登录').click();
    await expect(button('我的策略')).toBeVisible();
  }
  async function loadReport(action: string, items: unknown[]) {
    const read = page.waitForResponse(res => new URL(res.url()).pathname === endpoint, {timeout: 8000});
    await button(action).click();
    const response = await read;
    expect(response.status()).toBe(200);
    expect(response.headers()['cache-control']).toBe('no-store');
    expect(isDeepStrictEqual(await response.json(), {items}), 'API 必须逐字段匹配指定报告').toBe(true);
  }
  await page.setViewportSize({width: 1440, height: 940});
  await page.goto('/');
  await login('reviewer35', process.env.AQS_T35_PASSWORD!);
  await loadReport('我的策略', [expected]);
  await expect(panel).toBeVisible();
  for (const text of ['真实历史模拟','已停机','已暂停并恢复','未授资格','仅本人可见',
    expected.mission, String(expected.calls) + ' 次', String(expected.tokens) + ' Token',
    '模型费用估算', '¥' + decimal(expected.estimated_micro_fen, 8)]) {
    await expect(panel).toContainText(text);
  }
  await expect(panel.getByRole('button')).toHaveCount(0);
  await expect(panel).not.toContainText(/合成研究|手动录入/);
  const toggle = panel.locator('summary');
  await toggle.click();
  await expect(panel.locator('details code')).toHaveText([
    expected.approval, expected.rounds[0].protocol, expected.rounds[1].protocol,
  ]);
  await toggle.click();
  for (const row of expected.rounds) {
    const card = panel.getByRole('article',{name: '第 ' + row.round + ' 轮'});
    await expect(card).toContainText(row.selected);
    await expect(card.getByText('仅复盘失败记录，不进入资格评定', {exact:true}))
      .toHaveCount(row.risk === 'REJECT' ? 1 : 0);
    const metrics = {
      '接收反馈': meanings[row.received], '本轮反馈': meanings[row.feedback],
      '评估天数': row.days+' 天', '成交笔数': row.fills+' 笔', '模拟收益率': decimal(row.return_bps, 2)+'%',
      '基准收益率': decimal(row.benchmark_bps, 2)+'%', '最大回撤': decimal(row.drawdown_bps, 2)+'%',
      '交易成本': '¥'+decimal(row.cost_fen, 2), '目标权重': decimal(row.weight_bps, 2)+'%',
      '风险检查': row.risk === 'PASS' ? '通过' : '拒绝', '本地账本复核': '通过', '历史回放': '一致',
    };
    for (const [label, value] of Object.entries(metrics)) {
      const pair = card.locator('dl > div').filter({has:page.getByText(label, {exact:true})});
      await expect(pair.locator('dd')).toHaveText(value);
    }
  }
  await expect(panel).not.toContainText('独立审计');
  for (const [name,width,height] of [['desktop',1440,940],['narrow',390,844]] as const) {
    await page.setViewportSize({width,height});
    await expect(page.locator('input[type=password]')).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await panel.screenshot({path: resolve(process.env.AQS_BROWSER_RUN!, name+'.png')});
  }
  await page.setViewportSize({width:1440,height:940});
  await loadReport('刷新列表', [expected]);
  await expect(panel).toHaveCount(1);
  await button('退出登录').click();
  await expect(panel).toHaveCount(0);
  await login('superadmin', process.env.AQS_WORKSPACE_TEST_PASSWORD!);
  await loadReport('我的策略', []);
  await expect(page.getByRole('heading',{name:'暂无策略'})).toBeVisible();
  await expect(panel).toHaveCount(0);
  const count = reads;
  await button('策略排行').click();
  await expect(page.getByRole('heading', {name:'暂无策略'})).toBeVisible();
  await expect(panel).toHaveCount(0);
  await expect(page.locator('main')).not.toContainText(expected.mission);
  expect(reads).toBe(count);
  expect(failures).toEqual([]);
});
