import { test, expect } from '@playwright/test';
import { execFileSync, spawn, type ChildProcess } from 'node:child_process';
import { createServer } from 'node:net';
import { once } from 'node:events';
import { writeFileSync, renameSync } from 'node:fs';
import { resolve } from 'node:path';

const home = process.env.AQS_BROWSER_RUN!;
const root = resolve('..');
const py = process.env.AQS_TEST_PYTHON!;
const env = { ...process.env, PYTHONPATH: '.', PYTHONUTF8: '1', LAB_OFFLINE: '1', AQS_PROFILE: 'LAB_OFFLINE' };
const processes: ChildProcess[] = [];
const path = '/api/v1/research/missions/alpha';
const args = (name: string, ...cmd: string[]) =>
  ['-B','-m','scripts.run_mission_console','--workspace',resolve(home, name),...cmd];
const cli = (name: string, ...cmd: string[]) => JSON.parse(execFileSync(py, args(name,...cmd),
  { cwd: root, env, windowsHide: true, encoding: 'utf8', timeout: 45000 }));
function launch(name: string, ...cmd: string[]) {
  const proc = spawn(py, args(name,...cmd), {cwd: root, env, windowsHide: true});
  processes.push(proc);
  proc.stderr.on('data', chunk => process.stderr.write(chunk));
  proc.stdout.on('data', chunk => process.stdout.write(chunk));
  return proc;
}
async function serve(name: string, access = 'operator') {
  const sock = createServer().listen(0,'127.0.0.1');
  await once(sock,'listening');
  const address = sock.address();
  if (!address || typeof address === 'string') throw new Error('loopback port unavailable');
  sock.close();
  await once(sock,'close');
  const origin = 'http://127.0.0.1:' + address.port;
  const proc = launch(name,'serve','--access',access,'--port',String(address.port),
    '--dist',resolve(process.env.AQS_BUILD_HOME!,'dist'));
  await expect.poll(async () => {
    if (proc.exitCode !== null) throw new Error('server exited');
    try { return (await fetch(origin+path)).status; } catch { return 0; }
  }, {timeout:25000}).toBe(200);
  return origin;
}
test.beforeEach(async ({context}) => {
  test.setTimeout(150000);
  await context.route('**/*', route => new URL(route.request().url()).hostname === '127.0.0.1'
    ? route.continue() : route.abort());
});
test.afterEach(async () => {
  for (const proc of processes.splice(0)) {
    if (proc.exitCode === null && proc.signalCode === null) {
      const done = once(proc,'exit');
      proc.kill();
      await done;
    }
  }
});
test('same Mission, closed page, stale click, reconnect, physical stop receipt', async ({page,context,request}) => {
  cli('auto','init');
  const url = await serve('auto');
  const detail = async () => (await request.get(url+path)).json();
  await page.goto(url+'/#missions');
  const button = (name:string) => page.getByRole('button',{name,exact:true});
  await expect(button('公共群聊')).toHaveCount(1);
  await expect(button('启动研究')).toBeEnabled();
  const original = await detail();
  await page.route('**/alpha/actions',async route => {
    const other = await request.post(url+path+'/actions',{headers:{Origin:url},
      data:{action:'PAUSE',version:original.version,mode:original.mode}});
    expect(other.status()).toBe(200);
    await route.continue();
  },{times:1});
  await button('暂停任务').click();
  await expect(page.getByText(/版本已过期/)).toBeVisible();
  await button('恢复任务').click();
  await button('启动研究').click();
  await expect(page.getByRole('heading',{name:'窗口已排队'})).toBeVisible();
  await page.close();
  expect((await detail()).rounds).toBe(0);
  const worker = launch('auto','worker');
  const exit = once(worker,'exit');
  await expect.poll(async()=> (await detail()).rounds,{timeout:90000}).toBe(2);
  const api = await detail();
  const status = cli('auto','status','--mission','alpha');
  expect(status.evidence).toEqual(api.evidence);
  expect(status.events).toEqual(api.events);
  expect(status.version).toBe(api.version);
  expect(api.evidence[0].digest).toBe(api.evidence[1].previous);
  const current = await context.newPage();
  await current.goto(url+'/#missions');
  const events = current.locator('[data-event]');
  await expect(events).toHaveCount(api.events.length);
  for (const row of api.evidence) {
    await expect(current.locator('[data-digest="'+row.digest+'"]')).toHaveCount(1);
  }
  await context.setOffline(true);
  await expect(current.getByText('连接中断')).toBeVisible();
  await expect(current.getByRole('button',{name:'全局停止'})).toBeDisabled();
  await context.setOffline(false);
  await expect(current.getByText('已同步')).toBeVisible();
  const ids = await events.evaluateAll(nodes=>nodes.map(n=>n.getAttribute('data-event')));
  expect(ids.sort()).toEqual(api.events.map((x:{id:string})=>x.id).sort());
  for (const [width,height] of [[1920,1080],[2560,1440],[3840,2160],[390,844]]) {
    await current.setViewportSize({width,height});
    expect(await current.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
    await current.screenshot({path:resolve(home,'mission-'+width+'.png'),fullPage:true});
  }
  const viewer = await context.newPage();
  await viewer.goto(await serve('auto','viewer')+'/#missions');
  await expect(viewer.getByText(/只读权限/)).toBeVisible();
  await expect(viewer.getByRole('button',{name:'全局停止'})).toHaveCount(0);
  await current.setViewportSize({width:1440,height:960});
  current.once('dialog',d=>d.accept());
  await current.getByRole('button',{name:'全局停止'}).click();
  await expect(current.getByText('停止已确认')).toBeVisible({timeout:15000});
  expect((await exit)[0]).toBe(0);
  const stopped = await detail();
  expect(stopped.control.pending).toEqual([]);
  expect(stopped.control.status).toBe('STOPPED');
  expect(stopped.budget).toEqual(api.budget);
  await current.screenshot({path:resolve(home,'stopped.png'),fullPage:true});
  writeFileSync(resolve(home,'snapshots.json'),JSON.stringify({original,api,status,ids,stopped},null,2),{flag:'wx'});
});

test('bounded approval can be refused and granted with an explicit receipt', async ({page}) => {
  cli('approval','init','--mode','APPROVAL');
  const url=await serve('approval');
  await page.goto(url+'/#missions');
  const click = (name:string) => page.getByRole('button',{name,exact:true}).click();
  await expect(page.getByRole('button',{name:'生成提案'})).toBeVisible();
  await click('生成提案');
  await click('拒绝提案');
  await expect(page.getByRole('heading',{name:'提案已拒绝'})).toBeVisible();
  await click('生成提案');
  await page.screenshot({path:resolve(home,'proposal.png'),fullPage:true});
  await click('批准本轮');
  await expect(page.getByRole('heading',{name:'窗口已排队'})).toBeVisible();
  expect(cli('approval','status').rounds).toBe(0);
});

test('guided direction and missing feed leave the independent stop gate usable', async ({page}) => {
  cli('guided','init','--mode','GUIDED');
  const url=await serve('guided');
  await page.goto(url+'/#missions');
  const start=page.getByRole('button',{name:'启动研究'});
  await expect(start).toBeDisabled();
  await page.getByLabel('研究方向').selectOption('fixture-stock-t31-alpha');
  await expect(start).toBeEnabled();
  const feed=resolve(home,'guided/alpha/data/000001.csv');
  renameSync(feed,feed+'.absent');
  await expect(page.getByRole('heading',{name:'行情缺失'})).toBeVisible();
  await expect(start).toHaveCount(0);
  page.once('dialog',d=>d.accept());
  await page.getByRole('button',{name:'全局停止'}).click();
  await expect(page.getByRole('heading',{name:/等待停止回执/})).toBeVisible();
  await page.screenshot({path:resolve(home,'pending.png'),fullPage:true});
  expect(cli('guided','status').control.pending).toEqual(['scheduler']);
  expect(cli('guided','worker','--ticks','1').executed).toBe(0);
  await expect(page.getByRole('heading',{name:'停止已确认'})).toBeVisible();
});

test('F01 queued approval expires before the worker runs, without a revision change', async ({page,context,request}) => {
  cli('expiry','init','--mode','APPROVAL');
  const url = await serve('expiry');
  const api = async () => (await request.get(url+path)).json();
  const heading = page.locator('.mc-control h2');
  const click = (name:string) => page.getByRole('button',{name,exact:true}).click();
  const posts:string[] = [];
  page.on('request', r => { if (r.method()==='POST') posts.push(r.url()); });
  await page.goto(url+'/#missions');
  await click('生成提案');
  await click('批准本轮');
  await expect(heading).toHaveText('窗口已排队');
  const queued = await api();
  expect(queued.reason).toBe('WINDOW_QUEUED');
  await expect.poll(async () => (await api()).reason,{timeout:82000,intervals:[1500]}).toBe('APPROVAL_EXPIRED');
  const expired = await api();
  expect(expired.revision).toBe(queued.revision);
  expect(expired.queued).toBe(true);
  expect(expired.actions).toEqual(['STOP']);
  await expect(heading).toHaveText('批准已过期');
  await context.setOffline(true);
  await expect(page.locator('.mc-stream')).toHaveText('连接中断');
  await context.setOffline(false);
  await expect(page.locator('.mc-stream')).toHaveText('已同步');
  await expect(heading).toHaveText('批准已过期');
  const fresh = page.waitForResponse(url+path);
  await click('刷新');
  await fresh;
  await expect(page.locator('.mc-stream')).toHaveText('已同步');
  await expect(heading).toHaveText('批准已过期');
  await expect(page.locator('[data-event]').filter({hasText:'窗口已排队'})).toHaveCount(1);
  await expect(page.locator('[data-action]')).toHaveText(['全局停止']);
  expect(posts).toEqual([url+path+'/actions',url+path+'/actions']);
  expect(cli('expiry','worker','--ticks','1').executed).toBe(0);
  const after = await api();
  expect(after.budget).toEqual(queued.budget);
  expect(after.evidence).toEqual([]);
});

test('F02 reconnect and manual refresh independently recover the optional archive', async ({page,context}) => {
  cli('optional','init');
  const url=await serve('optional');
  const ref=url+'/api/v1/research/stock-reference';
  const warning=page.getByText('独立股票档案无法核验',{exact:true});
  const stream=page.locator('.mc-stream');
  const refresh=page.getByRole('button',{name:'刷新',exact:true});
  let reads=0, writes=0;
  page.on('request',r=>{ if(r.url()===ref) reads++; if(r.method()==='POST') writes++; });
  const interrupt = () => page.route(ref,route=>route.abort('internetdisconnected'),{times:1});
  await interrupt();
  await page.goto(url+'/#missions');
  await expect(warning).toBeVisible();
  await context.setOffline(true);
  await expect(stream).toHaveText('连接中断');
  await context.setOffline(false);
  await expect(stream).toHaveText('已同步');
  await expect.poll(()=>reads).toBe(2);
  await expect(warning).toHaveCount(0);
  await interrupt();
  await refresh.click();
  await expect(warning).toBeVisible();
  const response=page.waitForResponse(ref);
  await refresh.click();
  const missing=await response;
  expect(missing.status()).toBe(404);
  expect(await missing.json()).toEqual({detail:'NO_REFERENCE'});
  await expect(warning).toHaveCount(0);
  await expect(page.getByRole('heading',{name:/独立股票档案/})).toHaveCount(0);
  expect(reads).toBe(4);
  expect(writes).toBe(0);
});

test('F02 delayed valid reference cannot supersede a newer failed verification', async ({page}) => {
  cli('verified','init');
  const archive=resolve(home,'verified/reference');
  execFileSync(py,['-B','-m','scripts.run_autonomous_research','--stock-e2e','fees','--workspace',archive],
    {cwd:root,env,windowsHide:true,timeout:95000});
  const url=await serve('verified');
  const ref=url+'/api/v1/research/stock-reference';
  const evidence=page.getByRole('heading',{name:'独立股票档案 · v33-stock-fees'});
  const warning=page.getByText('独立股票档案无法核验',{exact:true});
  const refresh=page.getByRole('button',{name:'刷新',exact:true});
  let held=false,release!:()=>void;
  const gate=new Promise<void>(resolve=>{release=resolve;});
  const first=new Promise<void>((done,reject)=>{
    void page.route(ref,async route=>{
      try {
        const response=await route.fetch();
        expect(response.status()).toBe(200);
        held=true;
        await gate;
        await route.fulfill({response});
        done();
      } catch (err) { reject(err); }
    },{times:1});
  });
  await page.goto(url+'/#missions');
  await expect.poll(()=>held,{timeout:20000}).toBe(true);
  const policy=resolve(archive,'evaluation.json');
  renameSync(policy,policy+'.absent');
  const failed=page.waitForResponse(ref);
  await refresh.click();
  expect((await failed).status()).toBe(503);
  await expect(warning).toBeVisible();
  release();
  await first;
  await expect(warning).toBeVisible();
  await expect(evidence).toHaveCount(0);
  renameSync(policy+'.absent',policy);
  await refresh.click();
  await expect(evidence).toBeVisible({timeout:15000});
  await expect(warning).toHaveCount(0);
  await expect(page.locator('[data-digest]')).toHaveCount(0);
  await page.screenshot({path:resolve(home,'reference.png'),fullPage:true});
  renameSync(policy,policy+'.unavailable');
  await refresh.click();
  await expect(warning).toBeVisible();
  await expect(evidence).toHaveCount(0);
  expect(cli('verified','status').rounds).toBe(0);
});
