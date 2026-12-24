import { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { ChatPanel } from './ChatPanel';
import { ModelConfig } from './ModelConfigPanel';
import { ConsolePage, pages } from './ConsolePages';
import './style.css';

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
      <span className="muted">本地控制台 · 仅本机</span></header>
    <div className="layout">
      <nav aria-label="研究中心">{pages.map(([id, title]) =>
        <a key={id} href={`#${id}`} aria-current={route === id ? 'page' : undefined}>{title}</a>)}</nav>
      <main>{!page ? <section>
        <h1>页面未找到</h1>
        <p>请从导航选择研究中心。</p>
        <a href="#overview">返回研发总览</a>
      </section> : page[0] === 'models' ? <ModelConfig /> : <ConsolePage page={page[0]}/>}</main>
    </div>
    <ChatPanel />
  </>;
}

createRoot(document.getElementById('root')!).render(<App />);
