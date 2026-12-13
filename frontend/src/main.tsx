import { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { useOverview } from './useOverview';
import './style.css';

const pages = [
  ['overview', '研发总览'], ['research', '研究工作台'], ['evaluation', '回测评价'],
  ['audit', '独立审计'], ['replay', '历史回放'], ['assets', '研究资产'],
  ['memory', '记忆与进化'], ['data', '数据中心'], ['resources', '资源与预算'], ['safety', '独立安全'],
] as const;

function Overview() {
  const { overview, stream, reload } = useOverview();
  const channel: Record<typeof stream, string> = {
    idle: '事件通道未验证', connecting: '正在连接事件通道，快照可能过期',
    syncing: '正在同步快照，现有数据可能过期', open: '事件通道已连接',
    unsynced: '事件通道已建立，快照同步失败',
    offline: '事件通道断开，快照可能过期', denied: '事件通道未授权',
  };
  return <section aria-labelledby="overview-title">
    <div className="section-top"><div>
      <p className="eyebrow">RESEARCH OVERVIEW</p>
      <h1 id="overview-title">研发总览</h1>
    </div><button type="button" onClick={reload} disabled={overview.kind === 'loading'}>重新读取快照</button></div>
    <p className="notice" role="status">{channel[stream]}</p>
    {overview.kind === 'loading' && <p role="status">正在读取研发快照…</p>}
    {overview.kind === 'denied' && <p role="alert">无权读取研发快照。</p>}
    {overview.kind === 'unavailable' && <p role="alert">研发快照不可用，请检查服务后重试。</p>}
    {overview.kind === 'ready' && <>
      <dl className="metrics">
        <div><dt>研究项目</dt><dd>{overview.snapshot.researchProjects}</dd></div>
        <div><dt>进行中实验</dt><dd>{overview.snapshot.activeExperiments}</dd></div>
      </dl>
      {overview.snapshot.researchProjects === 0 && overview.snapshot.activeExperiments === 0 &&
        <p>服务未返回研究项目或进行中实验。</p>}
      <p className="muted">服务快照修订号：{overview.snapshot.revision}</p>
    </>}
  </section>;
}

function App() {
  const [route, setRoute] = useState(location.hash.slice(1) || 'overview');
  useEffect(() => {
    const navigate = () => setRoute(location.hash.slice(1) || 'overview');
    window.addEventListener('hashchange', navigate);
    return () => window.removeEventListener('hashchange', navigate);
  }, []);
  const page = pages.find(([id]) => id === route);
  return <>
    <header><span className="eyebrow">AI QUANT SUPER AGENT</span><strong>量化研究控制台</strong>
      <span className="muted">历史研发 · 只读</span></header>
    <div className="layout">
      <nav aria-label="研究中心">{pages.map(([id, title]) =>
        <a key={id} href={`#${id}`} aria-current={route === id ? 'page' : undefined}>{title}</a>)}</nav>
      <main>{route === 'overview' ? <Overview /> : <section>
        <h1>{page?.[1] ?? '页面未找到'}</h1>
        <p>{page ? '该中心尚未接入业务服务。' : '请从导航选择研究中心。'}</p>
        <a href="#overview">返回研发总览</a>
      </section>}</main>
    </div>
  </>;
}

createRoot(document.getElementById('root')!).render(<App />);
