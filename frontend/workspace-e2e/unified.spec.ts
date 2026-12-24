import { test, expect, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { resolve } from 'node:path';

const button = (page:Page,name:string) => page.getByRole('button',{name,exact:true});
const prefix = '/api/workspace/console/';
const desktop = {width:1440,height:940};
const phone = {width:390,height:844};

async function enter(page:Page,name:string,password:string,register=true) {
  await page.goto('/');
  if (register) await button(page,'注册账号').click();
  await page.getByLabel('用户名',{exact:true}).fill(name);
  await page.getByLabel('密码',{exact:true}).fill(password);
  if (register) await page.getByLabel('我已阅读并同意以上告知').check();
  await button(page,register?'创建账号':'登录').click();
  await expect(page.getByRole('heading',{name:'研发总览'})).toBeVisible();
  await expect(page.getByText('事件通道已连接',{exact:true})).toBeVisible({timeout:20000});
}

async function capture(page:Page,name:string) {
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await expect(page.locator('input[type=password]')).toHaveCount(0);
  await page.screenshot({path:resolve(process.env.AQS_BROWSER_RUN!,name+'.png')});
}

test.beforeEach(async ({context,baseURL})=>{
  await context.route('**/*',route=>new URL(route.request().url()).origin===baseURL
    ? route.continue() : route.abort());
});

test('旧控制台全部中心、实时连接与研究管理仅经工作台会话访问',async({page,baseURL})=>{
  const problems:string[]=[];
  const events = new Set<string>();
  page.on('pageerror',error=>problems.push(error.name));
  page.on('request',request=>{
    const url = new URL(request.url());
    if (url.origin!==baseURL || (url.pathname.startsWith('/api/') &&
        !url.pathname.startsWith('/api/workspace/') &&
        !url.pathname.startsWith('/api/v1/dashboard/model-config'))) problems.push('unexpected request');
    if (url.pathname.startsWith(prefix) && !request.headers().authorization) problems.push('missing session');
  });
  page.on('websocket',ws=>{
    const url = new URL(ws.url());
    if (url.host!==new URL(baseURL!).host || url.search || !url.pathname.startsWith(prefix)) problems.push('unexpected stream');
    events.add(url.pathname);
  });
  await page.setViewportSize(desktop);
  await enter(page,'center_'+randomUUID().slice(0,8),randomUUID());
  await expect(button(page,'新建研究任务')).toBeEnabled();
  await capture(page,'overview-desktop');
  await expect(button(page,'租户群聊')).toBeVisible();
  for (const [heading,key] of [
    ['研究工作台','research'],['回测评价','evaluation'],['独立审计','audit'],['历史回放','replay'],
    ['研究资产','assets'],['记忆与进化','memory'],['数据中心','data'],['资源与预算','resources'],
    ['独立安全','safety'],['调用记录','model-config/audits'],
  ]) {
    const result = page.waitForResponse(res=>new URL(res.url()).pathname===prefix+'dashboard/'+key);
    await button(page,heading).click();
    await expect(page.getByRole('heading',{name:heading,exact:true})).toBeVisible();
    expect((await result).status(),heading).toBe(200);
    await expect(page.locator('main [role=alert]'),heading).toHaveCount(0);
  }
  await button(page,'模型配置').click();
  await button(page,'其他角色与高级设置').click();
  await expect(page.getByRole('article',{name:/^A02/})).toBeVisible();
  await button(page,'研发总览').click();
  await button(page,'进入研究任务 →').click();
  await expect(page.getByText('没有已登记的任务')).toBeVisible();
  await expect(page.getByLabel('研究模式')).toHaveValue('AUTONOMOUS');
  await page.getByLabel('研究模式').selectOption('APPROVAL');
  await button(page,'新建研究任务').click();
  await button(page,'生成提案').click();
  await expect(button(page,'批准本轮')).toBeEnabled({timeout:20000});
  await button(page,'拒绝提案').click();
  await expect(page.locator('.mc-proposal')).toHaveCount(0);
  await expect(button(page,'停止本租户研究')).toBeEnabled();
  page.once('dialog',dialog=>dialog.accept());
  await button(page,'停止本租户研究').click();
  await expect(page.getByRole('heading',{name:'停止已确认'})).toBeVisible({timeout:40000});
  expect(events.has(prefix+'ws/events')).toBe(true);
  expect(events.has(prefix+'dashboard/events')).toBe(true);
  expect([...events].some(path=>path.startsWith(prefix+'research/missions/'))).toBe(true);
  expect(problems).toEqual([]);
});

test('租户群聊与离线任务贯通，换号清空，关页后回看后台两轮归档',async({page,context})=>{
  const password = randomUUID();
  const a='owner_'+randomUUID().slice(0,8), b='peer_'+randomUUID().slice(0,8);
  const note='蓝色窗口 '+randomUUID().slice(0,8);
  const send=async(p:Page,text:string)=>{
    const input = p.getByLabel('群聊消息');
    await input.fill(text);
    await button(p,'发送').click();
    await expect(input).toHaveValue('',{timeout:20000});
    await expect(p.getByRole('log').getByText(text,{exact:true})).toHaveCount(1);
  };
  await page.setViewportSize(desktop);
  await enter(page,a,password);
  await button(page,'新建研究任务').click();
  await expect(page.getByRole('heading',{name:'研究任务'})).toBeVisible();
  await expect(button(page,'启动研究')).toBeEnabled({timeout:20000});
  const marker = await page.locator('.mc-ident button[aria-pressed=true]').textContent();
  const id = marker?.match(/lab-[a-f0-9]+/)?.[0];
  if (!id) throw new Error('未显示当前任务编号');
  await button(page,'暂停任务').click();
  await button(page,'恢复任务').click();
  await expect(button(page,'启动研究')).toBeEnabled();
  await button(page,'租户群聊').click();
  await expect(page.getByText('群聊已连接')).toBeVisible({timeout:12000});
  await button(page,'成员与议题').click();
  await expect(button(page,'@A02')).toBeVisible();
  await page.getByLabel('新议题').fill('滚动检验');
  await button(page,'创建议题').click();
  await expect(page.getByLabel('发言与搜索议题')).not.toHaveValue('');
  await button(page,'成员与议题').click();
  await send(page,note);
  await page.getByLabel('检索群聊').fill(note);
  await button(page,'搜索').click();
  await expect(button(page,'返回群聊')).toBeVisible();
  await expect(page.getByRole('log').getByText(note)).toBeVisible();
  await button(page,'返回群聊').click();
  await send(page,'查看研究进度');
  const log = page.getByRole('log');
  await expect(log.locator('p').filter({hasText:id})).toBeVisible();
  await capture(page,'mission-chat');
  await send(page,'启动研究');
  const prompt = log.locator('p').filter({hasText:/确认研究 [0-9a-f]{12}/});
  await expect(prompt).toBeVisible();
  const code = (await prompt.textContent())?.match(/确认研究 [0-9a-f]{12}/)?.[0];
  if (!code) throw new Error('缺少待确认命令');
  await send(page,code);
  await expect(log.locator('p').filter({hasText:'操作已受理'})).toBeVisible();
  await page.close();

  const another = await context.newPage();
  await another.setViewportSize(phone);
  await enter(another,b,password);
  await button(another,'租户群聊').click();
  await expect(another.getByText('暂无消息。')).toBeVisible();
  await another.getByLabel('检索群聊').fill(note);
  await button(another,'搜索').click();
  await expect(another.getByText('未找到消息。')).toBeVisible();
  await button(another,'返回群聊').click();
  await send(another,'查看研究进度');
  await expect(another.getByRole('log').locator('p').filter({hasText:'请先在研究任务面板'})).toBeVisible();
  await expect(another.getByText(id,{exact:false})).toHaveCount(0);
  expect(await another.getByLabel('群聊消息').evaluate((field:HTMLInputElement)=>{
    const style = getComputedStyle(field);
    const canvas = document.createElement('canvas').getContext('2d')!;
    canvas.font = style.font;
    return canvas.measureText(field.placeholder).width <= field.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
  })).toBe(true);
  await capture(another,'chat-mobile');
  await another.getByLabel('群聊消息').fill('其他租户未发送的草稿');
  await button(another,'收起群聊').click();
  await button(another,'退出登录').click();
  await expect(button(another,'登录')).toBeVisible();
  await expect(button(another,'租户群聊')).toHaveCount(0);
  await another.getByLabel('用户名',{exact:true}).fill(a);
  await another.getByLabel('密码',{exact:true}).fill(password);
  await button(another,'登录').click();
  await expect(another.getByLabel('群聊消息')).toHaveValue('');
  await expect(another.getByRole('log').getByText(note)).toBeVisible();
  await button(another,'收起群聊').click();
  await button(another,'研究任务').click();
  await expect(another.getByRole('button',{name:'Mission / '+id})).toBeVisible({timeout:20000});
  const history=another.locator('[data-digest]');
  await expect(history).toHaveCount(2,{timeout:90000});
  const digests = await history.evaluateAll(items=>items.map(item=>item.getAttribute('data-digest')));
  expect(new Set(digests).size).toBe(2);
  await capture(another,'mission-mobile');
  await another.setViewportSize(desktop);
  await capture(another,'mission-done');
  for (const [title,selector] of [['研究工作台','.research-protocol'],['回测评价','.evaluation-entry'],
    ['研究资产','.asset-entry'],['数据中心','.data-snapshot']]) {
    await button(another,title).click();
    await expect(another.locator(selector).first(),title).toBeVisible({timeout:20000});
    if (title!=='数据中心') await expect(another.locator(selector).first()).toContainText(id);
    else {
      const entries = await another.locator(selector+' h2').evaluateAll(rows=>
        rows.map(row=>({caption:row.textContent, source:row.title})));
      expect(entries.length).toBeGreaterThan(1);
      for (const row of entries) {
        const [task,content] = row.source.split('/');
        expect(task).toBe(id);
        expect(row.caption).toContain(content.slice(0,12));
        expect(row.caption).toContain(id.slice(0,12));
      }
      expect(new Set(entries.map(row=>row.caption)).size).toBeGreaterThan(1);
    }
  }
  await button(another,'我的策略').click();
  await another.getByRole('button',{name:new RegExp(id)}).click();
  await expect(button(another,'版本 2')).toBeVisible();
  await expect(another.locator('main')).toContainText(digests[1]!);
  await button(another,'版本 1').click();
  await expect(another.locator('main')).toContainText(digests[0]!);
});

test('同时在线时仅本租户页面收到新消息，超级管理员的研究权限不扩展群聊范围',async({page,context})=>{
  const adminPassword = process.env.AQS_WORKSPACE_TEST_PASSWORD;
  if (!adminPassword) throw new Error('Require isolated synthetic admin fixture');
  const name = 'first_'+randomUUID().slice(0,8);
  const password = randomUUID();
  const same = await context.newPage();
  const peer = await context.newPage();
  const admin = await context.newPage();
  const open = async (current:Page) => {
    if (!await current.getByRole('log').isVisible()) await button(current,'租户群聊').click();
    await expect(current.getByText('群聊已连接')).toBeVisible({timeout:20000});
  };
  await enter(page,name,password);
  await open(page);
  await enter(same,name,password,false);
  await open(same);
  await enter(peer,'second_'+randomUUID().slice(0,8),randomUUID());
  await open(peer);
  await enter(admin,'superadmin',adminPassword,false);
  await open(admin);
  const evidence = '第一租户记录 '+randomUUID().slice(0,8);
  await page.getByLabel('群聊消息').fill(evidence);
  await button(page,'发送').click();
  for (const current of [page,same]) {
    await expect(current.getByRole('log').getByText(evidence,{exact:true})).toHaveCount(1,{timeout:12000});
  }
  for (const current of [peer,admin]) {
    await expect(current.getByRole('log').getByText(evidence)).toHaveCount(0);
    await current.getByLabel('检索群聊').fill(evidence);
    await button(current,'搜索').click();
    await expect(current.getByText('未找到消息。')).toBeVisible();
  }
  await same.getByLabel('群聊消息').fill('保留本次草稿');
  await button(same,'研究资产').click();
  await expect(same.getByLabel('群聊消息')).toHaveValue('保留本次草稿');
  await button(same,'收起群聊').click();
  await button(same,'退出登录').click();
  await expect(button(same,'登录')).toBeVisible();
  await expect(same.getByRole('log')).toHaveCount(0);
  await expect(page.getByText('群聊已连接')).toBeVisible();
});

test('原控制台书签登录后恢复，前进后退切换中心，退出和切号不保留管理视图',async({page})=>{
  const adminPassword = process.env.AQS_WORKSPACE_TEST_PASSWORD;
  if (!adminPassword) throw new Error('Require isolated synthetic admin fixture');
  const login = async (name:string,password:string,register=false)=>{
    if (register) await button(page,'注册账号').click();
    await page.getByLabel('用户名',{exact:true}).fill(name);
    await page.getByLabel('密码',{exact:true}).fill(password);
    if (register) await page.getByLabel('我已阅读并同意以上告知').check();
    await button(page,register?'创建账号':'登录').click();
  };
  const heading = (name:string)=>page.getByRole('heading',{name,exact:true});
  await page.goto('/#missions');
  await expect(button(page,'登录')).toBeVisible();
  await expect(heading('研究任务')).toHaveCount(0);
  await login('superadmin',adminPassword);
  await expect(heading('研究任务')).toBeVisible();
  await button(page,'研究工作台').click();
  await expect(page).toHaveURL(/\/#research$/);
  await page.goBack();
  await expect(heading('研究任务')).toBeVisible();
  await page.goForward();
  await expect(heading('研究工作台')).toBeVisible();
  await button(page,'用户研究').click();
  await expect(page).toHaveURL(/\/#accounts$/);
  await button(page,'访问审计').click();
  await button(page,'退出登录').click();
  await expect(button(page,'登录')).toBeVisible();
  await expect(page).toHaveURL(/\/$/);
  await login('user_'+randomUUID().slice(0,8),randomUUID(),true);
  await expect(heading('研发总览')).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/$/);
  await expect(button(page,'用户研究')).toHaveCount(0);
  await expect(heading('研发总览')).toBeVisible();
  await page.evaluate(()=>{location.hash='ranking';});
  await expect(page).toHaveURL(/\/$/);
  await expect(button(page,'策略排行')).toHaveCount(0);
  await page.evaluate(()=>{location.hash='research';});
  await expect(heading('研究工作台')).toBeVisible();
  await page.evaluate(()=>{location.hash='research/invalid';});
  await expect(heading('研发总览')).toBeVisible();
  await expect(page).toHaveURL(/\/$/);
});
