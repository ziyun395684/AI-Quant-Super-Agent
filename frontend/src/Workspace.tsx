import { useEffect, useRef, useState, type FormEvent } from 'react';
import { createRoot } from 'react-dom/client';
import { ChatPanel } from './ChatPanel';
import { ConsolePage, pages, type PageId } from './ConsolePages';
import { ConsoleTransport } from './consoleTransport';
import { WorkspaceModels } from './WorkspaceModels';
import { Accounts, AuditTrail, ModelOverview } from './WorkspaceAdmin';
import { Board, DetailView, Editor } from './WorkspaceStrategies';
import { ModelUsage } from './WorkspaceUsage';
import { Session, getNotice, signIn, message, type Notice, type User } from './workspaceApi';
import './style.css';
import './workspace.css';

function Brand() {
  return <div className="brand"><svg aria-hidden="true" width="34" height="34" viewBox="0 0 36 36" fill="none">
    <rect width="36" height="36" rx="10" fill="currentColor" />
    <path d="M7 25 17 8h2l10 17h-6l-5-9-5 9z" fill="#061b26"/>
    <circle cx="18" cy="24" r="2.5" fill="#061b26"/>
  </svg><span>AQS</span></div>;
}

function Entry({ enter, status }: { enter: (result: Awaited<ReturnType<typeof signIn>>) => void; status: string }) {
  const [register, setRegister] = useState(false);
  const [notice, setNotice] = useState<Notice>();
  const [accepted, setAccepted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!register) return;
    const controller = new AbortController();
    getNotice(controller.signal).then(result => {
      if (!controller.signal.aborted) setNotice(result);
    }).catch(() => {
      if (!controller.signal.aborted) setError('注册告知暂不可用，请返回登录后重试。');
    });
    return () => controller.abort();
  }, [register]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || (register && (!accepted || !notice))) return;
    const form = new FormData(event.currentTarget);
    setError('');
    setBusy(true);
    try {
      enter(await signIn(String(form.get('username')), String(form.get('password')), notice?.version));
    } catch (reason) {
      setBusy(false);
      setError(message(reason));
    }
  }
  return <main className="entry">
    <div className="entry-intro">
      <Brand />
      <div><p className="kicker">QUANTITATIVE RESEARCH</p>
        <h1>量化研究工作台</h1>
        <p>启动自主研究，和团队讨论假设，核对每轮试验与策略版本。</p>
      </div>
      <svg aria-hidden="true" className="strata" viewBox="0 0 500 180" fill="none">
        {Array.from({length: 21}, (_, i) =>
          <path key={i} opacity={1 - i / 26} stroke="currentColor" strokeWidth="1.2"
            d={'M0 ' + (150 - i * 5) + ' C 134 -105, 191 ' + (350 - i * 7) + ', 337 ' +
              (71 + i * 4) + ' S 467 ' + (96 - i * 5) + ', 500 ' + (25 + i * 4)} />)}
      </svg>
      <span className="offline">本机离线环境 · 未连接真实模型</span>
    </div>
    <div className="entry-card">
      <p className="kicker">AQS / WORKSPACE</p>
      <h2>{register ? '创建研究账号' : '登录工作台'}</h2>
      <p className="muted">{register ? '账号仅在本机工作台有效。' : '刷新页面后需要重新登录。'}</p>
      <form key={String(register)} className="fields" onSubmit={submit}>
        <label>用户名<input name="username" autoCapitalize="none" autoComplete="username" required
          pattern="[a-z][a-z0-9_]{2,31}" maxLength={32} placeholder="小写字母开头" /></label>
        {register && <small>3–32 个字符，可用小写字母、数字和下划线。</small>}
        <label>密码<input name="password" type="password" minLength={12} maxLength={128} required
          autoComplete={register ? 'new-password' : 'current-password'} placeholder="12–128 个字符" /></label>
        {register && <div className="consent">
          <b>注册前请阅读</b>
          <p>{notice?.notice ?? (error ? '无法确认告知版本。' : '正在读取注册告知…')}</p>
          <label className="check"><input type="checkbox" required checked={accepted} disabled={!notice}
            onChange={event => setAccepted(event.target.checked)} />我已阅读并同意以上告知</label>
        </div>}
        {(status || error) && <p role="alert">{error || status}</p>}
        <button className="primary" disabled={busy || (register && (!accepted || !notice))}>
          {busy ? '正在验证…' : register ? '创建账号' : '登录'}
        </button>
        <button type="button" className="link" disabled={busy} onClick={() => {
          setRegister(!register); setNotice(undefined); setAccepted(false); setError('');
        }}>{register ? '返回登录' : '注册账号'}</button>
      </form>
    </div>
  </main>;
}

type Menu = PageId | 'mine' | 'usage' | 'ranking' | 'accounts' | 'access-log';
const labels = {
  ...Object.fromEntries(pages) as Record<PageId,string>,
  mine: '我的策略', usage: '模型用量', ranking: '策略排行', accounts: '用户研究', 'access-log': '访问审计',
};

// Bookmarks identify a center only. Filters, users, drafts and object IDs stay in memory.
const adminPages = new Set<Menu>(['ranking','accounts','access-log']);
function bookmarkedPage(admin:boolean): Menu {
  const key = location.hash.slice(1) as Menu;
  return Object.hasOwn(labels,key) && (admin || !adminPages.has(key)) ? key : 'overview';
}

function resetLocation() {
  history.replaceState(null,'',location.pathname);
}

function Console({ session, leave }: { session: Session; leave: () => void }) {
  const { user } = session;
  const [menu, setMenu] = useState<Menu>(()=>bookmarkedPage(user.admin));
  const [detail, setDetail] = useState('');
  const [creating, setCreating] = useState(false);
  const [account, setAccount] = useState<{user: User; view: 'models' | 'usage'}>();
  const [owner, setOwner] = useState('');
  const [visit, setVisit] = useState(0);
  const [lost, setLost] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    let checking = false;
    const refresh = async () => {
      if (checking || document.hidden) return;
      checking = true;
      try {
        const actual = await session.read<User>('/me', signal);
        if (!signal.aborted) setLost(actual.id !== user.id || actual.admin !== user.admin);
      } catch {
        if (!signal.aborted) setLost(true);
      } finally { checking = false; }
    };
    const timer = window.setInterval(refresh, 60000);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [session, user]);

  function show(next: Menu, filter = '') {
    setMenu(next); setVisit(v => v + 1); setOwner(filter);
    setCreating(false); setDetail(''); setAccount(undefined);
  }
  useEffect(()=>{
    const restore = () => {
      const next = bookmarkedPage(user.admin);
      if (location.hash && location.hash !== '#'+next) resetLocation();
      show(next);
    };
    if (location.hash && location.hash !== '#'+bookmarkedPage(user.admin)) resetLocation();
    window.addEventListener('hashchange',restore);
    return ()=>window.removeEventListener('hashchange',restore);
  },[user.admin]);

  function navigate(next: Menu, filter = '') {
    if (adminPages.has(next) && !user.admin) return;
    if (bookmarkedPage(user.admin)!==next) history.pushState(null, '', location.pathname+'#'+next);
    show(next,filter);
  }
  const items = (keys: Menu[]) => keys.map(key =>
    <button key={key} aria-current={menu === key ? 'page' : undefined}
      onClick={() => navigate(key)}>{labels[key]}</button>);
  const back = () => navigate(menu, owner);
  const open = (id: string) => { setCreating(false); setDetail(id); };

  return <ConsoleTransport.Provider value={session}><div className="console">
    <header>
      <Brand/><span>量化研究工作台</span><small className="offline">本机离线</small>
      <div className="identity"><b>{user.username}</b>
        <span className="pill">{user.admin ? '超级管理员' : '研究员'}</span>
        <button className="link" onClick={leave}>退出登录</button>
      </div>
    </header>
    <nav aria-label="工作台导航">
      <div><p className="kicker">研究中心</p>{items(['overview','missions','research','mine'])}</div>
      <div><p className="kicker">验证与归档</p>{items(['evaluation','audit','replay','assets','memory','data'])}</div>
      <div><p className="kicker">模型与控制</p>{items(['models','usage','model-audits','resources','safety'])}</div>
      {user.admin && <div><p className="kicker">平台管理</p>{items(['ranking','accounts','access-log'])}</div>}
    </nav>
    <main key={visit}>
      {lost ? <p role="alert">暂时无法确认登录状态，请重新登录。</p>
        : creating ? <Editor session={session} cancel={back} saved={open}/>
        : detail ? <DetailView session={session} id={detail} back={back}/>
        : menu === 'models' ? <WorkspaceModels session={session}/>
        : menu === 'usage' ? <ModelUsage session={session}/>
        : menu === 'mine' || (user.admin && menu === 'ranking')
          ? <Board session={session} admin={menu === 'ranking'} owner={owner} open={open}
            create={() => setCreating(true)} />
        : user.admin && menu === 'accounts'
          ? account?.view === 'models' ? <ModelOverview session={session} account={account.user} back={back}/>
          : account?.view === 'usage' ? <ModelUsage session={session} inspect={account.user} back={back}/>
          : <Accounts session={session} show={(user,view) => setAccount({user,view})}
            strategies={name => navigate('ranking',name)}/>
        : menu === 'access-log' ? user.admin && <AuditTrail session={session}/>
        : menu !== 'accounts' && menu !== 'ranking' && <ConsolePage page={menu} onMissions={()=>navigate('missions')}/>}
    </main>
  </div>
    {!lost && <ChatPanel tenant={user.id}/>}
  </ConsoleTransport.Provider>;
}

function App() {
  const [session, setSession] = useState<Session>();
  const [status, setStatus] = useState('');
  const current = useRef<Session | undefined>(undefined);
  function open(data: Awaited<ReturnType<typeof signIn>>) {
    current.current = new Session(data, closed => {
      if (current.current !== closed) return;
      resetLocation();
      current.current = undefined; setSession(undefined);
      setStatus('登录已失效，请重新登录。');
    });
    setStatus('');
    setSession(current.current);
  }
  function leave() {
    if (!session) return;
    resetLocation();
    current.current = undefined;
    setSession(undefined);
    setStatus('');
    void session.logout().catch(() => false).then(ok => {
      if (!ok && !current.current) setStatus('页面已清空，未能确认服务端会话已注销。');
    });
  }
  return session ? <Console key={session.user.id} session={session} leave={leave}/> : <Entry enter={open} status={status}/>;
}

createRoot(document.getElementById('root')!).render(<App />);
