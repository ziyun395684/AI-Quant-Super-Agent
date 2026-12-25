import { test, expect } from '@playwright/test';
import { randomUUID } from 'node:crypto';

test('登录后复用 A02，不弹密码或重复发送', async ({page,context,baseURL}) => {
  const calls: string[]=[];
  await context.route('**/*', route => {
    const request=route.request();
    if(new URL(request.url()).origin!==baseURL) return route.abort();
    if(request.url().endsWith('/model-access/verify')&&request.method()==='POST'){
      calls.push(request.postData()||'');
    }
    return route.continue();
  });
  const btn=(name:string)=>page.getByRole('button',{name,exact:true});
  await page.goto('/');
  await btn('注册账号').click();
  await page.getByLabel('用户名',{exact:true}).fill('test_'+randomUUID().slice(0,8));
  await page.getByLabel('密码',{exact:true}).fill(randomUUID());
  await page.getByLabel('我已阅读并同意以上告知').check();
  await btn('创建账号').click();
  await btn('模型配置').click();
  const panel=page.getByRole('region',{name:'个人模型接入'});
  const key=randomUUID();
  await panel.getByLabel('API Key',{exact:true}).fill(key);
  await panel.getByLabel('每月预算（元）').fill('5.00');
  await btn('保存并自动配置').click();
  await expect(panel.getByText('已完成配置',{exact:true})).toBeVisible();
  expect(calls).toHaveLength(0);
  await btn('验证一次').click();
  await expect(panel.getByText(/用量待核对/)).toBeVisible();
  expect(calls).toHaveLength(1);
  expect(Object.keys(JSON.parse(calls[0])).sort()).toEqual(['limitFen','purpose','revision','version']);
  await expect(btn('验证一次')).toHaveCount(0);
  expect((await page.content()).includes(key)).toBe(false);
  for(const width of [1440,390]){
    await page.setViewportSize({width,height:870});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBeTruthy();
  }
  await btn('退出登录').click();
  expect(calls).toHaveLength(1);
});
