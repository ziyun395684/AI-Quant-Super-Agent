import { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { ChatPanel } from './ChatPanel';
import { ModelAudits } from './ModelAuditPanel';
import { ModelConfig } from './ModelConfigPanel';
import { useOverview } from './useOverview';
import { useResearch } from './useResearch';
import { useMemory } from './useMemory';
import { useData } from './useData';
import { useAssets } from './useAssets';
import { useAudit } from './useAudit';
import { useReplay } from './useReplay';
import { useResources } from './useResources';
import { useSafety } from './useSafety';
import { useEvaluation } from './useEvaluation';
import { MissionPanel } from './MissionPanel';
import './style.css';

const pages = [
  ['overview', '研发总览'], ['missions', '研究任务'], ['research', '研究工作台'], ['evaluation', '回测评价'],
  ['audit', '独立审计'], ['replay', '历史回放'], ['assets', '研究资产'],
  ['memory', '记忆与进化'], ['data', '数据中心'], ['resources', '资源与预算'], ['safety', '独立安全'],
  ['models', '模型配置'], ['model-audits', '调用记录'],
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

function Research() {
  const { research, reload } = useResearch();
  const outcome: Record<string, string> = {
    COMPLETED: '已完成', FAILED: '失败', CANCELLED: '已取消',
  };
  return <section aria-labelledby="research-title">
    <div className="section-top"><div>
      <p className="eyebrow">RESEARCH WORKBENCH</p>
      <h1 id="research-title">研究工作台</h1>
    </div><button type="button" onClick={reload} disabled={research.kind === 'loading'}>重新读取研究数据</button></div>
    {research.kind === 'loading' && <p role="status">正在读取研究数据…</p>}
    {research.kind === 'denied' && <p role="alert">无权读取研究数据。</p>}
    {research.kind === 'unavailable' && <p role="alert">研究数据不可用，请检查服务后重试。</p>}
    {research.kind === 'ready' && <>
      {research.snapshot.protocols.length === 0 &&
        <p>尚未登记冻结协议或实验尝试。</p>}
      {research.snapshot.protocols.map((protocol) => <article key={protocol.protocolId} className="research-protocol">
        <h2>{protocol.protocolId}</h2>
        <p className="muted">冻结时间：{protocol.frozenAt}</p>
        <p>已登记尝试：{protocol.attempts.length}</p>
        {protocol.attempts.length > 0 && <ul>
          {protocol.attempts.map((attempt) => <li key={attempt.attemptId}>
            {attempt.attemptId} · {attempt.startedAt} · {attempt.outcome ? (outcome[attempt.outcome] ?? attempt.outcome) : '进行中'}
          </li>)}
        </ul>}
      </article>)}
      <p className="muted">服务快照修订号：{research.snapshot.revision}</p>
    </>}
  </section>;
}

function Memory() {
  const { memory, reload } = useMemory();
  const typeLabel: Record<string, string> = {
    WORK: '工作记忆', EXPERIMENT: '实验记忆', MARKET: '市场记忆',
    STRATEGY: '策略记忆', ENGINEERING: '工程记忆', HUMAN_DECISION: '人类决策',
  };
  return <section aria-labelledby="memory-title">
    <div className="section-top"><div>
      <p className="eyebrow">MEMORY &amp; EVOLUTION</p>
      <h1 id="memory-title">记忆与进化</h1>
    </div><button type="button" onClick={reload} disabled={memory.kind === 'loading'}>重新读取记忆</button></div>
    {memory.kind === 'loading' && <p role="status">正在读取记忆数据…</p>}
    {memory.kind === 'denied' && <p role="alert">无权读取记忆数据。</p>}
    {memory.kind === 'unavailable' && <p role="alert">记忆数据不可用，请检查服务后重试。</p>}
    {memory.kind === 'ready' && <>
      {memory.snapshot.memories.length === 0 &&
        <p>暂无已验证的共享记忆。</p>}
      {memory.snapshot.memories.map((item) => <article key={item.memoryId} className="memory-entry">
        <h2>{item.memoryId} · {typeLabel[item.memoryType] ?? item.memoryType}</h2>
        <p>{item.content}</p>
        <p className="muted">Owner：{item.ownerAgent} · 置信度 {item.confidence.toFixed(2)} · {item.createdAt}</p>
      </article>)}
      <p className="muted">服务快照修订号：{memory.snapshot.revision}</p>
    </>}
  </section>;
}

function Data() {
  const { data, reload } = useData();
  return <section aria-labelledby="data-title">
    <div className="section-top"><div>
      <p className="eyebrow">DATA CENTER</p>
      <h1 id="data-title">数据中心</h1>
    </div><button type="button" onClick={reload} disabled={data.kind === 'loading'}>重新读取数据快照</button></div>
    {data.kind === 'loading' && <p role="status">正在读取数据快照…</p>}
    {data.kind === 'denied' && <p role="alert">无权读取数据快照。</p>}
    {data.kind === 'unavailable' && <p role="alert">数据快照不可用，请检查服务后重试。</p>}
    {data.kind === 'ready' && <>
      {data.snapshot.snapshots.length === 0 && <p>暂无冻结的 PIT 数据快照。</p>}
      {data.snapshot.snapshots.map((item) => <article key={item.snapshotId} className="data-snapshot">
        <h2>{item.snapshotId.slice(0, 12)}…</h2>
        <p className="muted">数据集版本 v{item.datasetVersion} · 截至 {item.asOf} · {item.pointCount} 个数据点</p>
      </article>)}
      <p className="muted">服务快照修订号：{data.snapshot.revision}</p>
    </>}
  </section>;
}

function Assets() {
  const { assets, reload } = useAssets();
  const stateLabel: Record<string, string> = {
    CANDIDATE: '候选', SYNTHETIC_REVIEWED: '合成复核', ARCHIVED: '已归档', INVALIDATED: '已失效',
  };
  return <section aria-labelledby="assets-title">
    <div className="section-top"><div>
      <p className="eyebrow">RESEARCH ASSETS</p>
      <h1 id="assets-title">研究资产</h1>
    </div><button type="button" onClick={reload} disabled={assets.kind === 'loading'}>重新读取资产</button></div>
    {assets.kind === 'loading' && <p role="status">正在读取研究资产…</p>}
    {assets.kind === 'denied' && <p role="alert">无权读取研究资产。</p>}
    {assets.kind === 'unavailable' && <p role="alert">研究资产不可用，请检查服务后重试。</p>}
    {assets.kind === 'ready' && <>
      {assets.snapshot.assets.length === 0 && <p>尚未登记合成策略资产。</p>}
      {assets.snapshot.assets.map((item) => <article key={item.assetId} className="asset-entry">
        <h2>{item.assetId} · {stateLabel[item.state] ?? item.state}</h2>
        <p className="muted">候选摘要：{item.candidateDigest.slice(0, 12)}… · 代码摘要：{item.codeDigest.slice(0, 12)}…</p>
        <p className="muted">复核：{item.reviewId ?? '未复核'} · 更新时间：{item.updatedAt}</p>
      </article>)}
      <p className="muted">服务快照修订号：{assets.snapshot.revision}</p>
    </>}
  </section>;
}

function Audit() {
  const { audit, reload } = useAudit();
  const decisionLabel: Record<string, string> = {
    PASS: '通过', REJECT: '拒绝', INCONCLUSIVE: '未定论',
  };
  return <section aria-labelledby="audit-title">
    <div className="section-top"><div>
      <p className="eyebrow">INDEPENDENT AUDIT</p>
      <h1 id="audit-title">独立审计</h1>
    </div><button type="button" onClick={reload} disabled={audit.kind === 'loading'}>重新读取审计记录</button></div>
    {audit.kind === 'loading' && <p role="status">正在读取独立审计记录…</p>}
    {audit.kind === 'denied' && <p role="alert">无权读取独立审计记录。</p>}
    {audit.kind === 'unavailable' && <p role="alert">独立审计记录不可用，请检查服务后重试。</p>}
    {audit.kind === 'ready' && <>
      {audit.snapshot.reviews.length === 0 && <p>暂无独立审计记录。</p>}
      {audit.snapshot.reviews.map((item) => <article key={item.reviewId} className="audit-entry">
        <h2>{item.reviewId} · {decisionLabel[item.decision] ?? item.decision}</h2>
        <p className="muted">候选：{item.candidateId} · 审计角色：{item.reviewerId}</p>
        <p className="muted">原因：{item.reasonCode} · 硬失败：{item.hardFailures.length === 0 ? '无' : item.hardFailures.join('、')}</p>
        <p className="muted">时间：{item.createdAt}</p>
      </article>)}
      <p className="muted">服务快照修订号：{audit.snapshot.revision}</p>
    </>}
  </section>;
}

function Replay() {
  const { replay, reload } = useReplay();
  const sideLabel: Record<string, string> = { BUY: '买入', SELL: '卖出' };
  return <section aria-labelledby="replay-title">
    <div className="section-top"><div>
      <p className="eyebrow">REPLAY LEDGER</p>
      <h1 id="replay-title">历史回放</h1>
    </div><button type="button" onClick={reload} disabled={replay.kind === 'loading'}>重新读取回放记录</button></div>
    {replay.kind === 'loading' && <p role="status">正在读取历史回放记录…</p>}
    {replay.kind === 'denied' && <p role="alert">无权读取历史回放记录。</p>}
    {replay.kind === 'unavailable' && <p role="alert">历史回放记录不可用，请检查服务后重试。</p>}
    {replay.kind === 'ready' && <>
      {replay.snapshot.accounts.length === 0 && <p>暂无历史回放记录。</p>}
      {replay.snapshot.accounts.map((item) => <article key={item.accountId} className="replay-account">
        <h2>{item.accountId}</h2>
        <p className="muted">初始资金：{item.initialCash} · 现金：{item.cash} · 已实现盈亏：{item.realizedPnl}</p>
        {item.fills.length === 0 && <p className="muted">暂无模拟成交。</p>}
        {item.fills.map((fill) => <p key={fill.fillId} className="muted">
          {sideLabel[fill.side] ?? fill.side} {fill.instrument} × {fill.quantity} @ {fill.price} · 费用 {fill.fee}
        </p>)}
      </article>)}
      <p className="muted">服务快照修订号：{replay.snapshot.revision}</p>
    </>}
  </section>;
}

function Resources() {
  const { resources, reload } = useResources();
  const tierLabel: Record<string, string> = {
    global_monthly: '全局月度', global_daily: '全局每日', project: '项目', task: '任务',
  };
  const yuan = (cents: number) => (cents / 100).toFixed(2);
  return <section aria-labelledby="resources-title">
    <div className="section-top"><div>
      <p className="eyebrow">RESOURCES &amp; BUDGET</p>
      <h1 id="resources-title">资源与预算</h1>
    </div><button type="button" onClick={reload} disabled={resources.kind === 'loading'}>重新读取预算</button></div>
    {resources.kind === 'loading' && <p role="status">正在读取资源与预算…</p>}
    {resources.kind === 'denied' && <p role="alert">无权读取资源与预算。</p>}
    {resources.kind === 'unavailable' && <p role="alert">资源与预算不可用，请检查服务后重试。</p>}
    {resources.kind === 'ready' && <>
      {resources.snapshot.circuits.length > 0 && <p role="alert">
        已熔断：{resources.snapshot.circuits.map((item) =>
          `${tierLabel[item.tier] ?? item.tier} ${item.scopeKey}（${item.openedAt}）`).join('、')}
      </p>}
      {resources.snapshot.accounts.length === 0 && <p>暂无预算账户。</p>}
      {resources.snapshot.accounts.map((item) => <article key={`${item.tier}:${item.scopeKey}`} className="budget-account">
        <h2>{tierLabel[item.tier] ?? item.tier} · {item.scopeKey}</h2>
        <p className="muted">限额：{yuan(item.limitCents)} 元 · 已用：{yuan(item.spentCents)} 元 · 预留：{yuan(item.reservedCents)} 元</p>
        <p className="muted">修订版本：{item.version}</p>
      </article>)}
      <p className="muted">服务快照修订号：{resources.snapshot.revision}</p>
    </>}
  </section>;
}

function Safety() {
  const { safety, reload } = useSafety();
  const statusLabel: Record<string, string> = {
    RUNNING: '运行中', STOPPING: '停止中', STOPPED: '已停止', RECOVERING: '恢复中',
  };
  const modeLabel: Record<string, string> = {
    AUTONOMOUS: '全自主', GUIDED: '人工指导', APPROVAL: '人工审批',
  };
  return <section aria-labelledby="safety-title">
    <div className="section-top"><div>
      <p className="eyebrow">SAFETY CONTROL</p>
      <h1 id="safety-title">独立安全</h1>
    </div><button type="button" onClick={reload} disabled={safety.kind === 'loading'}>重新读取安全状态</button></div>
    {safety.kind === 'loading' && <p role="status">正在读取安全控制状态…</p>}
    {safety.kind === 'denied' && <p role="alert">无权读取安全控制状态。</p>}
    {safety.kind === 'unavailable' && <p role="alert">安全控制状态不可用，请检查服务后重试。</p>}
    {safety.kind === 'ready' && <>
      {safety.snapshot.state === null
        ? <p>尚未初始化安全控制状态。</p>
        : <article className="safety-state">
          <h2>控制状态：{statusLabel[safety.snapshot.state.status] ?? safety.snapshot.state.status}</h2>
          <p className="muted">围栏令牌：{safety.snapshot.state.fencingToken} · 操作人：{safety.snapshot.state.actor}</p>
          <p className="muted">原因：{safety.snapshot.state.reason || '无'} · 更新时间：{safety.snapshot.state.updatedAt}</p>
        </article>}
      {safety.snapshot.mode !== null && <article className="safety-mode">
        <h2>运行模式：{modeLabel[safety.snapshot.mode.mode] ?? safety.snapshot.mode.mode}</h2>
        <p className="muted">生效范围：{safety.snapshot.mode.scope} · 修订版本：{safety.snapshot.mode.revision} · 更新时间：{safety.snapshot.mode.updatedAt}</p>
      </article>}
      {safety.snapshot.audits.length === 0 && <p>暂无安全控制审计记录。</p>}
      {safety.snapshot.audits.map((item) => <article key={item.auditId} className="safety-audit">
        <h2>{item.operation} · 围栏 {item.fencingToken}</h2>
        <p className="muted">操作人：{item.actor} · 原因：{item.reason || '无'} · 时间：{item.createdAt}</p>
      </article>)}
      <p className="muted">服务快照修订号：{safety.snapshot.revision}</p>
    </>}
  </section>;
}

function Evaluation() {
  const { evaluation, reload } = useEvaluation();
  const percent = (value: number) => `${(value * 100).toFixed(2)}%`;
  return <section aria-labelledby="evaluation-title">
    <div className="section-top"><div>
      <p className="eyebrow">BACKTEST EVALUATION</p>
      <h1 id="evaluation-title">回测评价</h1>
    </div><button type="button" onClick={reload} disabled={evaluation.kind === 'loading'}>重新读取回测评价</button></div>
    {evaluation.kind === 'loading' && <p role="status">正在读取回测评价…</p>}
    {evaluation.kind === 'denied' && <p role="alert">无权读取回测评价。</p>}
    {evaluation.kind === 'unavailable' && <p role="alert">回测评价不可用，请检查服务后重试。</p>}
    {evaluation.kind === 'ready' && <>
      {evaluation.snapshot.evaluations.length === 0 && <p>暂无回测评价记录。</p>}
      {evaluation.snapshot.evaluations.map((item) => <article key={item.attemptId} className="evaluation-entry">
        <h2>#{item.rank} · {item.protocolId} / {item.attemptId}</h2>
        <p className="muted">总收益率：{percent(item.totalReturn)} · 最大回撤：{percent(item.maxDrawdown)} · 累计手续费：{item.totalFees}</p>
        <p className="muted">数据版本：v{item.datasetVersion} · 数据点：{item.pointCount} · 期间：{item.start} 至 {item.end}</p>
        <p className="muted">结果证据摘要：{item.evidenceDigest.slice(0, 12)}…</p>
      </article>)}
      <p className="muted">服务快照修订号：{evaluation.snapshot.revision}</p>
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
      <span className="muted">本地控制台 · 仅本机</span></header>
    <div className="layout">
      <nav aria-label="研究中心">{pages.map(([id, title]) =>
        <a key={id} href={`#${id}`} aria-current={route === id ? 'page' : undefined}>{title}</a>)}</nav>
      <main>{route === 'overview' ? <Overview /> : route === 'missions' ? <MissionPanel /> : route === 'research' ? <Research /> : route === 'memory' ? <Memory /> : route === 'data' ? <Data /> : route === 'assets' ? <Assets /> : route === 'audit' ? <Audit /> : route === 'replay' ? <Replay /> : route === 'resources' ? <Resources /> : route === 'safety' ? <Safety /> : route === 'evaluation' ? <Evaluation /> : route === 'models' ? <ModelConfig /> : route === 'model-audits' ? <ModelAudits /> : <section>
        <h1>{page?.[1] ?? '页面未找到'}</h1>
        <p>{page ? '该中心尚未接入业务服务。' : '请从导航选择研究中心。'}</p>
        <a href="#overview">返回研发总览</a>
      </section>}</main>
    </div>
    <ChatPanel />
  </>;
}

createRoot(document.getElementById('root')!).render(<App />);
