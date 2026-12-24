import { test, expect } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { resolve } from 'node:path';

test('两个账号从页面配置个人 Key 与预算，后台独立安装并复验', async ({page, context, baseURL}) => {
  const external: string[] = [];
  await context.route('**/*', route => {
    const u = new URL(route.request().url());
    if (u.origin !== baseURL || u.pathname.includes('/completions')) {
      external.push(u.hostname);
      return route.abort();
    }
    return route.continue();
  });
  const button = (name: string) => page.getByRole('button', {name, exact:true});
  const panel = page.getByRole('region', {name:'个人模型接入'});
  const field = panel.getByLabel('API Key', {exact:true});
  const money = panel.getByLabel('每月预算（元）');
  const password = randomUUID();
  const ids = ['left_', 'right_'].map(s => s+randomUUID().slice(0,8));
  async function enter(name: string, register: boolean) {
    if (register) await button('注册账号').click();
    await page.getByLabel('用户名', {exact:true}).fill(name);
    await page.getByLabel('密码', {exact:true}).fill(password);
    if (register) await page.getByLabel('我已阅读并同意以上告知').check();
    await button(register?'创建账号':'登录').click();
    await button('模型配置').click();
    await expect(button('其他角色与高级设置')).toHaveAttribute('aria-expanded','false');
    await expect(page.getByRole('article',{name:/^A02/})).toHaveCount(0);
    await expect(money).toBeEnabled();
  }
  const check = async (name: string) => {
    expect(await page.evaluate(() => document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
    await expect(field).toHaveValue('');
    await page.screenshot({path:resolve(process.env.AQS_BROWSER_RUN!,name+'.png'),
      mask:[page.locator('input[type=password]')],maskColor:'#0b1725'});
  };
  await page.setViewportSize({width:1440,height:940});
  await page.goto('/');
  for (const [i,name] of ids.entries()) {
    await enter(name,true);
    await expect(money).toHaveValue('0.00');
    await expect(panel.getByText('未配置', {exact:true})).toBeVisible();
    await money.fill('1.001');
    await button('保存并自动配置').click();
    await expect(panel.getByRole('alert')).toContainText('两位小数');
    await money.fill(i?'12.34':'3.21');
    await button('保存并自动配置').click();
    await expect(panel.getByRole('alert')).toContainText('API Key');
    const key='synthetic-'+randomUUID();
    await field.fill(key);
    await button('保存并自动配置').click();
    await expect(panel.getByText('正在自动配置', {exact:true})).toBeVisible();
    await expect(field).toHaveValue('');
    await expect(panel.getByText('已完成配置', {exact:true})).toBeVisible({timeout:105000});
    expect((await page.content()).includes(key)).toBe(false);
    await check(i?'access-mobile':'access-desktop');
    await button('退出登录').click();
    await page.setViewportSize({width:390,height:844});
  }
  await enter(ids[0],false);
  await expect(money).toHaveValue('3.21');
  await money.fill('8.90');
  await button('保存并自动配置').click();
  await expect(panel.getByText('预算已更新。')).toBeVisible();
  await button('暂停接入').click();
  await expect(panel.getByText('已暂停', {exact:true})).toBeVisible();
  await expect(money).toHaveValue('0.00');
  await money.fill('5.00');
  await button('保存并自动配置').click();
  await expect(panel.getByText('已完成配置', {exact:true})).toBeVisible({timeout:60000});
  await button('退出登录').click();
  await enter(ids[1],false);
  await expect(money).toHaveValue('12.34');
  await expect(panel.getByText('已完成配置', {exact:true})).toBeVisible();
  await button('退出登录').click();
  expect(external).toEqual([]);
});
